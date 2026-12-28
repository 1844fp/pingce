"""Reconcile the historical case source bytes, page locations and scenario arithmetic."""
import argparse
from decimal import Decimal as D
import hashlib
import json
from pathlib import Path
import re


def verify(case):
    def load(name):
        return json.loads((case / name).read_bytes(), parse_float=D)

    expected = {r["file"]: r["sha256"] for r in load("evidence-hashes.json")}
    bindings, cases = {}, []
    pages = {}
    for row in load("evidence-locations.json"):
        name = row["source"]
        if name not in {"20f2024.txt", "20f2025.txt"}:
            continue
        if name not in pages:
            for filename in (name, name.replace(".txt", ".pdf")):
                raw = (case / "sources" / filename).read_bytes()
                digest = hashlib.sha256(raw).hexdigest()
                if digest != expected[filename]:
                    raise ValueError("source hash mismatch: " + filename)
                bindings[filename] = digest
            raw = (case / "sources" / name).read_text(encoding="utf-8")
            parts = re.split(r"=== PDF PAGE ([0-9]+) ===", raw)
            pages[name] = dict(zip(map(int, parts[1::2]), parts[2::2]))
        text = " ".join(row["row"].split())
        found = text in " ".join(pages[name][row["page"]].split())
        cases.append({"source": name, "page": row["page"], "row_sha256":
                      hashlib.sha256(text.encode()).hexdigest(), "located": found})
    spec = load("scenario-inputs.json")
    result = load("valuation-results.json")
    vals = []
    for label, s in spec["scenarios"].items():
        pv = D(0)
        for year in range(1, s["n"] + 1):
            growth = (1 + s["g"]) ** year
            eligible = D(spec["revenue_base"]) * growth * (1 - s["decay"]) ** (year - 1)
            cash = (eligible*s["margin"]*s["share"] - s["maintenance"]*growth)*(1-s["tax"])
            pv += cash / (1 + s["r"]) ** year
        difference = abs(pv - D(result[label]["value_CNY_thousand"]))
        vals.append({"scenario": label, "value_cny_100million": str((pv / 100000).quantize(D(".000001"))),
                     "within_one_yuan": difference <= D(".001")})
    for name in ("scenario-inputs.json", "valuation-results.json", "evidence-locations.json",
                 "evidence-hashes.json"):
        bindings[name] = hashlib.sha256((case / name).read_bytes()).hexdigest()
    return {"version": "bilibili-source-reference-v1", "source_sha256": bindings,
            "page_locators": cases, "scenario_recalculation": vals,
            "evidence": "original_pdf_hash_and_frozen_extracted_text_page_match",
            "semantic_relevance_labels": None, "human_validation": None,
            "assumptions": spec["status"], "release_eligible": False}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", type=Path)
    parser.add_argument("new_report", type=Path)
    args = parser.parse_args()
    report = verify(args.case)
    with args.new_report.open("x", encoding="utf-8") as out:
        json.dump(report, out, ensure_ascii=False, indent=2)
    raise SystemExit(int(not report["page_locators"] or not all(c["located"] for c in report["page_locators"])
                         or not all(c["within_one_yuan"] for c in report["scenario_recalculation"])))
