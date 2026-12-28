"""Reconcile final Bilibili delivery artifacts and individual model receipts, offline."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from apps.api.paper_metrics import latency
SOURCE = Path("E:/AI/codex/agent-team/deliveries/bilibili-20261126")


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def observed_count(value):
    return value if type(value) is int and value >= 0 else None


def extract_attempts(root):
    rows = []
    def add(path, scheme, role, provider, stage, data, usage, raw=None, locator=None):
        usage = usage or {}
        codex = provider == "local_codex"
        rows.append({
            "scheme": scheme, "role": role, "provider": provider, "stage": stage,
            "receipt": path.relative_to(root).as_posix(), "record": locator, "receipt_sha256": digest(path),
            "raw_sha256": digest(raw) if raw else None,
            "status": data.get("status") or "usage_receipt_only",
            "input": observed_count(usage.get("input_tokens" if codex else "prompt_tokens")),
            "output": observed_count(usage.get("output_tokens" if codex else "completion_tokens")),
            "cache": observed_count(usage.get("cached_input_tokens" if codex else "prompt_cache_hit_tokens")),
            "elapsed_ms": observed_count(data.get("elapsedMs")),
        })
    a = root / "A"
    for stage in ("V1", "V2", "V3", "V3-repair", "V3-repair-r2"):
        for path in sorted((a / stage).glob("*.json")):
            data = read(path)
            if data.get("inputSha256") or data.get("startedAt"):
                add(path, "A", "写作", "deepseek", stage, data, data.get("usage"))
    for path in sorted([*a.glob("paragraph-repair*receipt.json"), *a.glob("abstract-receipt.json")]):
        data = read(path)
        stage = "摘要" if path.name.startswith("abstract") else "段落返修"
        add(path, "A", "写作", "deepseek", stage, data, data.get("usage"))
    repairs = a / "V3-repair-manifest.json"
    if repairs.exists():
        for index, data in enumerate(read(repairs)["sections"]):
            if str(data.get("section", "")).startswith("accounting-"):
                add(repairs, "A", "写作", "deepseek", "会计措辞返修", data, data.get("usage"), locator=f"sections/{index}")
    for path in sorted([*a.glob("R[12]-*.receipt.json"), *a.glob("V3-定点返修复核.json")]):
        data = read(path)
        targeted = path.name.startswith("V3")
        if data.get("execution") != "installed Codex CLI account" and data.get("provider") != "installed Codex CLI ChatGPT login":
            raise ValueError(f"unknown review execution source: {path.name}")
        usage = data.get("usage")
        if isinstance(usage, list):
            if len(usage) > 1:
                raise ValueError(f"review contains multiple usage records requiring reconciliation: {path.name}")
            usage = next(iter(usage), None)
        add(path, "A", "审阅", "local_codex", "定点复核" if targeted else path.name.split("-")[0], data, usage)
    seen = set()
    for path in sorted((root / "B/reviews").glob("*.json")):
        if path.name.endswith((".raw.json", ".input.json", ".request.json")):
            continue
        data = read(path)
        if not data.get("startedAt") or data.get("provider") != "deepseek":
            continue
        raw = path.with_suffix(".raw.json")
        raw_data = read(raw) if raw.exists() else {}
        call_id = raw_data.get("id")
        if call_id and call_id in seen:
            raise ValueError(f"ambiguous duplicate provider call: {path.name}")
        if call_id:
            seen.add(call_id)
        usage = raw_data.get("usage") or (data.get("receipt") or {}).get("usage")
        add(path, "B", "审阅", "deepseek", data.get("round") or "未归类", data, usage, raw if raw.exists() else None)
    return rows


def group_totals(rows, fields):
    groups = defaultdict(list)
    for row in rows:
        groups[tuple(row[key] for key in fields)].append(row)
    result = []
    for identity, attempts in sorted(groups.items()):
        summary = dict(zip(fields, identity))
        summary.update(attempts=len(attempts), statuses=dict(Counter(r["status"] for r in attempts)))
        summary["latency"] = latency([r["elapsed_ms"] for r in attempts])
        for key in ("input", "output", "elapsed_ms"):
            known = [r[key] for r in attempts if r[key] is not None]
            summary[key] = sum(known) if known else None
            summary[key + "_known"] = len(known)
        result.append(summary)
    return result


def verify_exports(root):
    folder = root / "delivery"
    manifest = read(folder / "FINAL-DELIVERY-MANIFEST.json")
    expected = {f"{scheme}_{name}" for scheme in ("A","B") for name in ("正文稿.docx","红字审阅稿.docx","正文稿.pdf")}
    entries = manifest["files"]
    checks = []
    for name in sorted(expected):
        file = folder / name
        # Source manifest uses absolute Windows paths. Never follow paths from its content.
        matches = [item for item in entries if item["path"].replace("\\", "/").split("/")[-1] == name]
        ok = len(matches) == 1 and file.is_file() and matches[0]["sha256"] == digest(file)
        checks.append({"file":name, "matches_manifest":ok})
    return checks


def audit(root):
    rows = extract_attempts(root)
    totals = group_totals(rows, ("scheme","role","provider"))
    delivery_usage = read(root / "delivery/双稿用量.json")
    for r in totals:
        if r["provider"] == "deepseek":
            reported = delivery_usage[r["scheme"]]
            r["matches_delivery_usage"] = all(r[k] == reported[k] for k in ("input","output"))
            r["difference_from_delivery"] = {k:r[k]-reported[k] if r[k] is not None else None for k in ("input","output")}
    return {"schema":"paper-delivery-audit-v1", "source":str(root),
            "captured_at":datetime.now(timezone.utc).isoformat(),
            "stages":group_totals(rows, ("scheme","role","provider","stage")), "roles":totals,
            "exports":verify_exports(root), "receipts":rows,
            "unknown":["A 交付记录中另述的早期未计量请求","B 本机 Codex 写作用量","完整预登记任务分母","逐章独立质量验收","全工具尝试分母"],
            "release_status":"NEEDS_REVIEW"}


def markdown(report):
    lines = ["# 哔哩哔哩论文交付对账", "", f"读取时间 {report['captured_at']}。数据来自本地已留存的调用回执和最终交付清单。",
             "", "|方案|角色|平台|阶段|已见回执|有输入 / 有输出|已知输入 Token|已知输出 Token|有耗时回执|单笔 P95 毫秒|",
             "|---|---|---|---|---:|---:|---:|---:|---:|---:|"]
    for r in report["stages"]:
        measured = r["latency"]
        p95 = measured["p95_ms"] if measured["observed"] else "未知"
        lines.append(f"|{r['scheme']}|{r['role']}|{r['provider']}|{r['stage']}|{r['attempts']}|{r['input_known']} / {r['output_known']}|{r['input']}|{r['output']}|{measured['observed']}|{p95}|")
    passed = sum(r["matches_manifest"] for r in report["exports"])
    for row in report["roles"]:
        if row.get("matches_delivery_usage") is False:
            lines.extend(["", f"{row['scheme']} 逐条核对相对双稿用量汇总的差额为输入 {row['difference_from_delivery']['input']}、输出 {row['difference_from_delivery']['output']}。会计措辞返修另存于修订清单。"])
    lines.extend(["", f"最终导出文件指纹核对 {passed}/{len(report['exports'])}。失败调用若有用量也计入，缓存已包含在输入中。", "",
                  "仍待补证据：" + "、".join(report["unknown"]) + "。发布评估为待复核。"])
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=SOURCE)
    args = parser.parse_args()
    report = audit(args.source)
    for ext, content in [("json",json.dumps(report, ensure_ascii=False, indent=2)),("md",markdown(report))]:
        target = ROOT / f"reports/bilibili-delivery-audit.{ext}"
        temporary = target.with_suffix("." + ext + ".tmp")
        temporary.write_text(content, encoding="utf-8")
        temporary.replace(target)
