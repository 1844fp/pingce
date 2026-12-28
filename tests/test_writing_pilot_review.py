import json
from hashlib import sha256

import pytest

from scripts.writing_pilot_review import ROOT, digest, prepare


def test_business_pilot_labels_use_frozen_real_case_mapping(tmp_path):
    local = tmp_path / ".local"
    local.mkdir()
    outputs = '{"integrity":{"issues":[]}}'
    (local / "integrity-project.json").write_text('{"outputs":' + outputs + '}')
    report = tmp_path / "report.json"
    report.write_text(json.dumps(dict(
        mode="business", source_tree_sha256="source", corpus_sha256="corpus",
        sent=0, provider_calls=[], stages=[
            dict(stage="integrity", status="EXECUTED_NEEDS_REVIEW",
                 output_sha256=sha256(outputs.encode()).hexdigest()),
            dict(stage="revise", status="BUSINESS_PRECONDITION_OR_CAPABILITY"),
        ],
    )))
    package = prepare(report)
    template = package["annotation_template"]
    assert template["labels"] == []
    assert package["calibration"]["annotation_coverage"] == 0
    frozen = package["frozen_evaluation_report"]
    assert {row["status"] for row in frozen["run"]["results"]} == {"ERROR", "NEEDS_REVIEW"}
    template["labels"].append(dict(case_id="integrity:integrity", repetition=0,
                                   decision="PASS", reason="fixture reason"))
    calibration = prepare(report, labels=template)["calibration"]
    assert calibration["annotation_coverage"] == 0.5
    assert calibration["agreement"] is None
    template["labels"][0]["case_id"] = "integrity:revise"
    with pytest.raises(ValueError, match="no verified artifact"):
        prepare(report, labels=template)


def test_partial_provider_label_cannot_label_failed_stage(tmp_path):
    local = tmp_path / ".local"
    local.mkdir()
    artifact = local / "response-1.json"
    artifact.write_text('{"choices":[{"message":{"content":"fixture"}}]}')
    report = tmp_path / "report.json"
    report.write_text(json.dumps(dict(
        mode="business", sent=1, source_tree_sha256="source", corpus_sha256="corpus",
        stages=[dict(stage="defense", status="BUSINESS_OR_PROVIDER_FAILURE",
                     attempts=[dict(ordinal=2, status="BLOCKED", reason="INPUT_BYTES_LIMIT")])],
        provider_calls=[dict(stage="defense", ordinal=1, status="METERED", http_status=200,
                             response_sha256=digest(artifact), request_sha256="request")],
    )))
    package = prepare(report)
    labels = package["annotation_template"]
    labels["labels"].append(dict(case_id="ppt:defense:provider:1", repetition=0,
                                 decision="PASS", reason="fixture reason"))
    calibrated = prepare(report, labels=labels)
    assert calibrated["calibration"]["annotation_coverage"] == 0.5
    assert calibrated["calibration"]["agreement"] is None
    assert calibrated["release_approval"] is False
    results = calibrated["frozen_evaluation_report"]["run"]["results"]
    stage = next(row for row in results if row["case_id"] == "ppt:defense")
    assert stage["execution_outcome"] == "INCOMPLETE_AFTER_POLICY_BLOCK"
    assert stage["normalized_reason"] == "INPUT_BYTES_LIMIT"
    assert stage["original_execution_status"] == "BUSINESS_OR_PROVIDER_FAILURE"
    assert {row["case_id"]: row["status"] for row in results} == {
        "ppt:defense": "ERROR", "ppt:defense:provider:1": "NEEDS_REVIEW",
    }
    artifact.write_text("{}")
    assert prepare(report)["artifact_index"] == []
    with pytest.raises(ValueError, match="no verified artifact"):
        prepare(report, labels=labels)


def test_historical_hash_is_not_reviewable():
    packet = prepare(ROOT / "reports/real-writing-pilot-20261124.json")
    assert len(packet["tasks"]) == 17
    assert len({task["agent"] for task in packet["tasks"]}) == 10
    assert all(task["status"] == "NOT_COLLECTED" for task in packet["tasks"])
    assert packet["calibration"]["annotation_coverage"] == 0
    assert packet["calibration"]["agreement"] is None
    assert packet["status"] == "NEEDS_REVIEW"


def test_frozen_artifact_and_external_labels(tmp_path):
    artifact = tmp_path / "output.txt"
    artifact.write_text("fixture review text", encoding="utf-8")
    report = tmp_path / "run.json"
    report.write_text(json.dumps({
        "schema_version": "evaluation-report-v1",
        "run": {"id": "r1", "status": "COMPLETED", "spec": {
            "dataset_id": "d1", "evaluator_hash": "e1", "repetitions": 1,
            "dataset": {"cases": [{"id": "c1"}]},
        }, "results": [{"case_id": "c1", "repetition": 0, "status": "PASS"}]},
    }), encoding="utf-8")
    index = tmp_path / "index.json"
    index.write_text(json.dumps({
        "report_sha256": digest(report), "samples": [{
            "agent": "writing", "task": "reading", "case_id": "c1", "repetition": 0,
            "artifact": artifact.name, "artifact_sha256": digest(artifact),
        }],
    }), encoding="utf-8")
    packet = prepare(report, index)
    assert packet["calibration"]["annotated"] == 0
    labels = packet["annotation_template"]
    labels["labels"].append(
        dict(case_id="c1", repetition=0, decision="FAIL", reason="fixture reason")
    )
    calibrated = prepare(report, index, labels)
    assert calibrated["calibration"]["false_accepts"] == 1
    assert calibrated["release_approval"] is False
    artifact.write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError, match="digest mismatch"):
        prepare(report, index, labels)
