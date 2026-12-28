"""Score structured answers to the synthetic paper-stage benchmark.

Run with a UTF-8 JSON object mapping stage names to submitted answer objects.
An omitted field is missing evidence. A supplied incompatible value fails.
"""
import argparse
import hashlib
import json
from decimal import Decimal, InvalidOperation
from pathlib import Path


DATASET = Path(__file__).with_name("paper-stage-quality.v1.json")


def score(answers):
    dataset_bytes = DATASET.read_bytes()
    dataset = json.loads(dataset_bytes)
    if not isinstance(answers, dict) or answers.keys() - dataset["stages"].keys():
        raise ValueError("expected an object keyed by known stage names")
    source = dataset["source"]
    rate = Decimal(source["rate"])
    present_value = sum(Decimal(flow) / (1 + rate) ** year
                        for year, flow in enumerate(source["flows"], 1))
    results = {}
    for stage, expected in dataset["stages"].items():
        submitted = answers.get(stage, {})
        if not isinstance(submitted, dict):
            raise ValueError(f"{stage} requires an object")
        missing = []
        wrong = []
        for key, reference in expected.items():
            actual = submitted.get(key)
            if actual is None or actual == "":
                missing.append(key)
                continue
            if stage == "valuation" and key == "present_value":
                try:
                    number = Decimal(str(actual))
                    matches = number.is_finite() and number == present_value
                except InvalidOperation:
                    matches = False
            else:
                matches = type(actual) is type(reference) and actual == reference
            if not matches:
                wrong.append(key)
        results[stage] = {"status": "FAIL" if wrong else "NEEDS_REVIEW" if missing else "PASS",
                          "wrong": wrong, "missing": missing}
    return {"dataset": dataset["version"], "sha256": hashlib.sha256(dataset_bytes).hexdigest(),
            "evidence_mode": "synthetic", "release_eligible": False, "stages": results}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("answers", type=Path)
    args = parser.parse_args()
    report = score(json.loads(args.answers.read_text(encoding="utf-8-sig")))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    raise SystemExit(int(any(row["status"] != "PASS" for row in report["stages"].values())))
