"""Report offline agreement for one or two JSONL batches of paired decisions."""
import argparse
import json
from math import sqrt
from pathlib import Path

if __package__:
    from .calibrate_scores import analyze
else:
    from calibrate_scores import analyze


def read_batch(path):
    rows, seen = [], set()
    for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        if not line.strip():
            continue
        row = json.loads(line)
        if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not row["id"].strip():
            raise ValueError(f"Line {number}: id must be a nonempty string")
        if row["id"] in seen:
            raise ValueError(f"Line {number}: duplicate id")
        if any(row.get(key) is not None and type(row[key]) is not bool
               for key in ("human", "judge", "judge_b")):
            raise ValueError(f"Line {number}: decisions must be boolean or null")
        seen.add(row["id"])
        rows.append(row)
    return rows


def proportion(count, total):
    if not total:
        return dict(count=count, denominator=total, rate=None, wilson_95=None)
    rate = count / total
    z = 1.959963984540054
    scale = 1 + z**2 / total
    center = (rate + z**2 / (2 * total)) / scale
    radius = z * sqrt(rate * (1 - rate) / total + z**2 / (4 * total**2)) / scale
    return dict(count=count, denominator=total, rate=rate,
                wilson_95=[max(0, center - radius), min(1, center + radius)])


def paired(rows, prediction, reference):
    pairs = [row for row in rows if row.get(prediction) is not None and row.get(reference) is not None]
    result = dict(valid_pairs=len(pairs), coverage=proportion(len(pairs), len(rows)))
    if not pairs:
        result.update(agreement=proportion(0, 0), false_accept=proportion(0, 0),
                      false_reject=proportion(0, 0))
        return result
    # Reuse the calibration confusion rules with an in-memory paired-score projection.
    dataset_id, evaluator_hash = "paired-jsonl", prediction
    spec = dict(dataset_id=dataset_id, evaluator_hash=evaluator_hash, repetitions=1,
                dataset=dict(cases=[dict(id=row["id"]) for row in pairs]))
    report = dict(schema_version="evaluation-report-v1", run=dict(
        status="COMPLETED", spec=spec, results=[
            dict(case_id=row["id"], repetition=0, status="PASS" if row[prediction] else "FAIL")
            for row in pairs
        ],
    ))
    labels = dict(schema_version="evaluation-calibration-labels-v1", dataset_id=dataset_id,
                  evaluator_hash=evaluator_hash, labels=[
                      dict(case_id=row["id"], repetition=0, decision="PASS" if row[reference] else "FAIL",
                           reason="Imported paired decision")
                      for row in pairs
                  ])
    stats = analyze(report, labels)
    negatives = sum(not row[reference] for row in pairs)
    fa, fr = stats["false_accepts"], stats["false_rejects"]
    result.update(agreement=proportion(len(pairs) - fa - fr, len(pairs)),
                  false_accept=proportion(fa, negatives),
                  false_reject=proportion(fr, len(pairs) - negatives))
    return result


def summarize(rows):
    model_agreement = paired(rows, "judge_b", "judge")
    return dict(
        rows=len(rows),
        missing={key: sum(row.get(key) is None for row in rows) for key in ("human", "judge", "judge_b")},
        judge_vs_human=paired(rows, "judge", "human"),
        judge_b_vs_human=paired(rows, "judge_b", "human"),
        judge_b_vs_judge={key: model_agreement[key] for key in ("valid_pairs", "coverage", "agreement")},
    )


def compare(before, after):
    return {
        pair: {
            metric: (after[pair][metric]["rate"] - value["rate"]
                     if value["rate"] is not None and after[pair][metric]["rate"] is not None else None)
            for metric, value in before[pair].items() if isinstance(value, dict)
        }
        for pair in ("judge_vs_human", "judge_b_vs_human", "judge_b_vs_judge")
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    parser.add_argument("--compare", type=Path)
    parser.add_argument("--source", required=True, choices=("human", "synthetic"))
    args = parser.parse_args()
    try:
        baseline = summarize(read_batch(args.batch))
        result = dict(source=args.source, release_approval=False, baseline=baseline)
        if args.compare:
            candidate = summarize(read_batch(args.compare))
            result.update(candidate=candidate, rate_change=compare(baseline, candidate))
        print(json.dumps(result, indent=2, allow_nan=False))
    except (OSError, ValueError) as error:
        parser.exit(2, f"{error}\n")


if __name__ == "__main__":
    main()
