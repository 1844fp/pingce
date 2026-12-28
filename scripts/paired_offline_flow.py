"""Freeze and run both release workflows with the same offline provider."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4
from xml.etree import ElementTree as ET
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "work/paired-offline-flow"
RELEASES = Path("E:/AI/codex/agent-team/releases")
INSTALLED = Path("E:/AI/codex/writing-site")
ARMS = {"r7": "yanxu-internal-20261110-r7", "r10": "yanxu-internal-20261114-r10"}


def sha(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def inventory(root):
    return {p.relative_to(root).as_posix(): sha(p) for p in sorted(root.rglob("*")) if p.is_file()}


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def freeze_modules():
    lock = INSTALLED / "package-lock.json"
    expected = json.loads(lock.read_text())["packages"]
    installed = json.loads((INSTALLED / "node_modules/.package-lock.json").read_text())["packages"]
    for name, meta in installed.items():
        if name not in expected or any(meta.get(k) != expected[name].get(k) for k in ("version", "integrity")):
            raise ValueError(f"Installed dependency mismatch: {name}")
    snapshot = WORK / "deps" / sha(lock)[:16]
    modules = snapshot / "node_modules"
    manifest = snapshot / "dependency-files.json"
    if not manifest.exists():
        modules.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(INSTALLED / "node_modules", modules)
        write_json(manifest, inventory(modules))
    if inventory(modules) != json.loads(manifest.read_text(encoding="utf8")):
        raise ValueError("Frozen dependency files changed")
    return snapshot, manifest


def verify_export(path):
    with ZipFile(path) as archive:
        if archive.testzip():
            raise ValueError("Broken ZIP member")
        for name in archive.namelist():
            if name.endswith((".xml", ".rels")):
                ET.fromstring(archive.read(name))
        main = "word/document.xml" if path.suffix == ".docx" else "ppt/slides/slide1.xml"
        content = "".join(ET.fromstring(archive.read(main)).itertext())
        if ("受控" if path.suffix == ".pptx" else "本段") not in content:
            raise ValueError(f"Controlled content missing from {main}")
        return {"bytes": path.stat().st_size, "sha256": sha(path), "members": len(archive.namelist()), "xml_checked": True}


def main():
    deps, deps_manifest = freeze_modules()
    run = deps / "runs" / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex[:8])
    run.mkdir(parents=True)
    print(run, flush=True)
    harness = Path(shutil.copy(ROOT / "scripts/paired_offline_flow.mjs", run))
    inputs = Path(shutil.copy(ROOT / "scripts/paired_offline_flow_input.json", run))
    summary = {"schema": "yanxu-paired-offline-v1", "input_sha256": sha(inputs), "harness_sha256": sha(harness), "dependency_inventory_sha256": sha(deps_manifest), "node": subprocess.check_output(["node", "--version"], text=True).strip(), "external_model_calls": 0, "gate": "NEEDS_REVIEW", "quality_validated": False, "arms": {}}
    for arm, release in ARMS.items():
        target = RELEASES / release / "writing-site"
        lock = sha(target / "package-lock.json")
        if lock != sha(INSTALLED / "package-lock.json"):
            raise ValueError("Release lock differs from dependency snapshot")
        dest = run / arm
        shutil.copytree(target / "src", dest / "src")
        for name in ("package.json", "package-lock.json"):
            shutil.copyfile(target / name, dest / name)
        write_json(dest / "source-files.json", inventory(dest))
        safe_env = {k: v for k, v in os.environ.items() if k.upper() in {"PATH", "SYSTEMROOT", "TEMP", "TMP", "WINDIR"}}
        result = subprocess.run(["node", "--permission", f"--allow-fs-read={run}", f"--allow-fs-read={deps / 'node_modules'}", f"--allow-fs-write={dest}", harness, dest, inputs], env=safe_env, cwd=dest, capture_output=True, text=True, encoding="utf8")
        if result.stderr:
            (dest / "stderr.txt").write_text(result.stderr, encoding="utf8")
            print(result.stderr[-1600:])
        report = json.loads((dest / "result.json").read_text(encoding="utf8")) if (dest / "result.json").exists() else {}
        exports = {ext: verify_export(dest / f"export.{ext}") for ext in ("docx", "pptx") if (dest / f"export.{ext}").exists()}
        complete = result.returncode == 0 and report.get("complete") and len(exports) == 2
        summary["arms"][arm] = {"release": release, "source_inventory_sha256": sha(dest / "source-files.json"), "release_lock_sha256": lock, "complete": bool(complete), "exports": exports, "stages": report.get("stages", []), "error": report.get("error"), "exit_code": result.returncode, "report_sha256": sha(dest / "result.json") if report else None}
        print(arm, bool(complete), report.get("error"), flush=True)
    write_json(run / "summary.json", summary)
    return 0 if all(a["complete"] for a in summary["arms"].values()) else 1


if __name__ == "__main__":
    sys.exit(main())
