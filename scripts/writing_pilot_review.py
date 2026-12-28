"""Build a private review manifest or calibrate separately supplied human labels."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

if __package__:
    from .calibrate_scores import ROOT, analyze, output_path
else:
    from calibrate_scores import ROOT, analyze, output_path


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def freeze_pilot(report, report_hash, tasks):
    cases, results = [], []
    for row in tasks:
        if "execution" not in row:
            continue
        case_id = f'{row["agent"]}:{row["task"]}'
        source = dict(agent=row["agent"], task=row["task"],
                      source_sha256=report["source_tree_sha256"],
                      corpus_sha256=report["corpus_sha256"])
        cases.append(dict(id=case_id, input=source))
        status = row["execution"]["status"]
        outcome = {
            "BLOCKED": "POLICY_BLOCK",
            "BUSINESS_PRECONDITION_OR_CAPABILITY": "BUSINESS_FAILURE",
            "BUSINESS_OR_PROVIDER_FAILURE": "UNRESOLVED_TARGET_OR_BUSINESS_FAILURE",
            "RUNNER_FAILURE": "UNRESOLVED_RUNNER_FAILURE",
            "EXECUTED_NEEDS_REVIEW": "EXECUTED",
        }.get(status, "UNKNOWN_EXECUTION_OUTCOME")
        if status == "BUSINESS_OR_PROVIDER_FAILURE" and any(
            (call.get("http_status") or 0) >= 400 for call in row["provider_calls"]
        ):
            outcome = "TARGET_CALL_ERROR"
        if row["execution"].get("later_policy_block"):
            outcome = "INCOMPLETE_AFTER_POLICY_BLOCK"
        result = dict(case_id=case_id, repetition=0, execution_outcome=outcome,
                      original_execution_status=status, scorer_error=None, status="ERROR")
        if outcome == "INCOMPLETE_AFTER_POLICY_BLOCK":
            result["normalized_reason"] = row["execution"]["later_policy_block"]
        for sample in row["samples"]:
            if sample.get("unit") == "provider_partial":
                partial_id = f'{case_id}:provider:{sample["ordinal"]}'
                sample.update(case_id=partial_id, repetition=0)
                cases.append(dict(id=partial_id, input=dict(
                    source, unit="provider_partial", request_sha256=sample["request_sha256"],
                )))
                results.append(dict(case_id=partial_id, repetition=0, status="NEEDS_REVIEW",
                                    execution_outcome="PROVIDER_PARTIAL", scorer_error=None,
                                    output_sha256=sample["output_sha256"],
                                    artifact_sha256=sample["artifact_sha256"]))
                continue
            sample.update(case_id=case_id, repetition=0)
            result.update(status="NEEDS_REVIEW", output_sha256=sample["output_sha256"],
                          artifact_sha256=sample["artifact_sha256"])
        results.append(result)
    if not cases:
        raise ValueError("Pilot contains no recorded cases")
    dataset = dict(cases=cases, source_report_sha256=report_hash)
    return dict(schema_version="evaluation-report-v1", run=dict(
        id=f"writing-pilot-{report_hash}", status="COMPLETED", results=results,
        spec=dict(repetitions=1, dataset=dataset,
                  dataset_id=sha256(json.dumps(dataset, sort_keys=True).encode()).hexdigest(),
                  evaluator_hash=digest(Path(__file__))),
    ))


def provider_partial_samples(report_path, calls):
    private = report_path.parent / ".local"
    for call in calls:
        if call["status"] != "METERED" or call.get("http_status") != 200:
            continue
        ordinal = call["ordinal"]
        if type(ordinal) is not int or ordinal < 1:
            raise ValueError("Invalid provider call ordinal")
        artifact = (private / f"response-{ordinal}.json").resolve()
        if not artifact.is_relative_to(report_path.parent.resolve()):
            raise ValueError("Provider artifact escapes pilot directory")
        if not artifact.is_file() or digest(artifact) != call["response_sha256"]:
            continue
        choices = read(artifact).get("choices", [])
        content = choices[0].get("message", {}).get("content") if choices else None
        if not isinstance(content, str) or not content.strip():
            continue
        yield dict(unit="provider_partial", evidence_mode="real_provider",
                   ordinal=ordinal, artifact=str(artifact), content_locator="/choices/0/message/content",
                   request_sha256=call["request_sha256"], artifact_sha256=call["response_sha256"],
                   output_sha256=sha256(content.encode()).hexdigest())


def prepare(report_path, index_path=None, labels=None):
    report = read(report_path)
    matrix = read(ROOT / "benchmarks/yanxu/monitoring-cases.v1.json")
    tasks = [
        dict(agent=agent, task=task, route=route, rubric=rubric, samples=[])
        for route in ("website", "local_only")
        for agent, entries in matrix[route].items()
        for task, rubric in entries.items()
    ]
    by_task = {(row["agent"], row["task"]): row for row in tasks}
    calibration = dict(annotation_coverage=0, agreement=None, annotated=0)
    template = None
    frozen = None
    report_hash = digest(report_path)
    observed = {}
    if index_path is not None:
        index = read(index_path)
        if index["report_sha256"] != report_hash:
            raise ValueError("Frozen report digest mismatch")
        run = report["run"]
        template = dict(
            schema_version="evaluation-calibration-labels-v1", run_id=run["id"],
            dataset_id=run["spec"]["dataset_id"], evaluator_hash=run["spec"]["evaluator_hash"],
            labels=[],
        )
        if labels is not None and labels.get("run_id") != template["run_id"]:
            raise ValueError("Human labels must identify the frozen run")
        calibration = analyze(report, template if labels is None else labels)
        results = {(r["case_id"], r["repetition"]): r for r in run["results"]}
        seen = set()
        for sample in index["samples"]:
            key = (sample["case_id"], sample["repetition"])
            if key in seen:
                raise ValueError("Duplicate artifact mapping")
            seen.add(key)
            result = results[key]
            task = by_task[sample["agent"], sample["task"]]
            artifact = (index_path.parent / sample["artifact"]).resolve()
            if not artifact.is_relative_to(index_path.parent.resolve()):
                raise ValueError("Artifact must be inside the private index directory")
            if artifact.stat().st_size == 0 or digest(artifact) != sample["artifact_sha256"]:
                raise ValueError("Empty artifact or artifact digest mismatch")
            task["samples"].append(dict(
                case_id=key[0], repetition=key[1], artifact=str(artifact),
                artifact_sha256=sample["artifact_sha256"],
                original_status=result.get("original_status", result["status"]),
            ))
        if labels is not None and any(
            (label["case_id"], label["repetition"]) not in seen for label in labels["labels"]
        ):
            raise ValueError("Human label has no verified review artifact")
    elif report.get("mode") == "business":
        if type(report.get("sent")) is not int:
            raise ValueError("The live pilot report has not reached its final summary")
        observed = {stage["stage"]: stage for stage in report["stages"]}
        if len(observed) != len(report["stages"]):
            raise ValueError("Duplicate pilot stages")
        if observed.keys() - {row["task"] for row in tasks}:
            raise ValueError("Pilot stage is absent from the review matrix")
        for row in tasks:
            stage = observed.get(row["task"])
            if stage is None:
                continue
            row["execution"] = {
                key: stage.get(key) for key in ("status", "failure_code", "elapsed_ms")
            }
            calls = [call for call in report["provider_calls"] if call["stage"] == row["task"]]
            successful = {call["ordinal"] for call in calls
                          if call["status"] == "METERED" and call.get("http_status") == 200}
            if stage["status"] == "BUSINESS_OR_PROVIDER_FAILURE" and successful:
                blocked = next((attempt for attempt in stage.get("attempts", [])
                                if attempt["status"] == "BLOCKED"
                                and attempt["ordinal"] > min(successful)
                                and all(call["ordinal"] != attempt["ordinal"] for call in calls)), None)
                if blocked:
                    row["execution"]["later_policy_block"] = blocked["reason"]
            row["provider_calls"] = [
                {key: call.get(key) for key in ("status", "http_status", "usage", "elapsed_ms")}
                for call in calls
            ]
            if stage["status"] != "EXECUTED_NEEDS_REVIEW":
                partial = list(provider_partial_samples(report_path, calls))
                row["samples"].extend(partial)
                row["partial_review_status"] = (
                    "NEEDS_REVIEW" if partial else "MISSING_VERIFIED_PROVIDER_TEXT"
                ) if calls else None
            if stage["status"] == "EXECUTED_NEEDS_REVIEW":
                private_dir = (report_path.parent / ".local").resolve()
                artifact = (private_dir / (row["task"] + "-project.json")).resolve()
                if not artifact.is_relative_to(report_path.parent.resolve()):
                    raise ValueError("Private artifact escapes pilot directory")
                outputs = json.dumps(read(artifact)["outputs"], ensure_ascii=False, separators=(",", ":"))
                if sha256(outputs.encode()).hexdigest() != stage["output_sha256"]:
                    raise ValueError("Pilot outputs do not match the frozen digest")
                row["samples"].append(dict(artifact=str(artifact), artifact_sha256=digest(artifact),
                                           output_sha256=stage["output_sha256"], unit="business_stage",
                                           evidence_mode="provider_observed" if calls else "no_provider_call"))
        frozen = freeze_pilot(report, report_hash, tasks)
        run = frozen["run"]
        template = dict(schema_version="evaluation-calibration-labels-v1", run_id=run["id"],
                        dataset_id=run["spec"]["dataset_id"],
                        evaluator_hash=run["spec"]["evaluator_hash"], labels=[])
        if labels is not None:
            allowed = {(sample["case_id"], sample["repetition"])
                       for row in tasks for sample in row["samples"]}
            if labels.get("run_id") != run["id"] or any(
                (label["case_id"], label["repetition"]) not in allowed for label in labels["labels"]
            ):
                raise ValueError("Human label has no verified artifact bound to this run")
        calibration = analyze(frozen, template if labels is None else labels)
    elif labels is not None:
        raise ValueError("Calibration requires a frozen report and reviewable artifacts")
    for row in tasks:
        row["status"] = "NEEDS_REVIEW" if any(
            sample.get("unit") != "provider_partial" for sample in row["samples"]
        ) else "NOT_COLLECTED"
    return dict(
        schema_version="writing-private-review-v1", status="NEEDS_REVIEW",
        release_approval=False, source_report_sha256=report_hash,
        matrix_version=matrix["version"], tasks=tasks,
        calibration=calibration, annotation_template=template,
        frozen_evaluation_report=frozen,
        artifact_index=[dict(agent=row["agent"], task=row["task"], **sample)
                        for row in tasks for sample in row["samples"]],
        review_fields=[
            "facts", "numbers_and_citations", "source_locators", "retrieval_recall",
            "latency_ms", "provider_usage", "target_call_error", "business_failure",
            "scorer_error",
        ],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--index", type=Path)
    parser.add_argument("--labels", type=Path)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    try:
        paths = [path.resolve() for path in (args.report, args.index, args.labels) if path]
        if any(not path.is_relative_to(ROOT) for path in paths):
            raise ValueError("Inputs must be within the project root")
        result = prepare(args.report, args.index, read(args.labels) if args.labels else None)
        if result["frozen_evaluation_report"] is not None and ".local" not in Path(args.output).resolve().parts:
            raise ValueError("Pilot review output must stay in a private .local directory")
        payload = json.dumps(result, ensure_ascii=False, indent=2)
        with output_path(args.output).open("x", encoding="utf-8") as handle:
            handle.write(payload + "\n")
    except (OSError, KeyError, ValueError, TypeError) as error:
        parser.exit(2, f"Review import rejected ({type(error).__name__}).\n")


if __name__ == "__main__":
    main()
