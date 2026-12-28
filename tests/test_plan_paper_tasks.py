import hashlib
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from scripts.plan_paper_tasks import build
from apps.api.paper_metrics import Manifest, reconcile
from apps.api.paper_inbox import automatic_snapshot
from apps.api.writing_event_receiver import create_app

BASE = Path(__file__).resolve().parents[1] / "benchmarks/yanxu"


@pytest.mark.parametrize("scheme,writer", [("A", "deepseek"), ("B", "local-codex")])
def test_planned_chapters_and_rounds(scheme, writer):
    data = json.loads((BASE / f"paper-plan-demo-{scheme}.json").read_bytes())
    bundle = build(data)
    manifest = Manifest.model_validate(bundle["manifest"])
    assert len(manifest.tasks) == len(set(bundle["task_slots"].values())) == 16
    assert all(t.agent == writer for t in manifest.tasks if t.stage == "draft")
    assert all(t.agent != writer for t in manifest.tasks if t.stage == "review-2")
    assert manifest.tasks[-1].due_at.isoformat() == data["deadline"]
    assert build(data) == bundle
    with pytest.raises(ValueError, match="missing producer"):
        build(dict(data, evidence_mode="real"))
    jobs = {key: f"job-{i}" for i, key in enumerate(bundle["task_slots"])}
    with pytest.raises(ValueError, match="missing producer stage"):
        build(dict(data, evidence_mode="real", producer_job_ids=jobs))
    assignments = {key: {"stage": "draft", "role": "writing"} for key in jobs}
    actual = build(dict(data, evidence_mode="real", producer_job_ids=jobs, producer_assignments=assignments))
    expected = hashlib.sha256(b"yanxu-writing-task-v1\0job-0").hexdigest()[:32]
    assert actual["task_slots"]["plan"] == expected


def test_planned_review_accepts_receiver_admission_without_completing(tmp_path):
    data = json.loads((BASE / "paper-plan-demo-A.json").read_bytes())
    slot = "review-1/案例测算"
    assignment = {"stage": "revise", "role": "integrity"}
    bundle = build(dict(data, producer_assignments={slot: assignment}, budget_cny_fen=125))
    manifest = Manifest.model_validate(bundle["manifest"])
    assert manifest.budget_cny_fen == 125
    due = manifest.tasks[-1].due_at
    path = tmp_path / "receiver.db"
    client = TestClient(create_app(path, "fixture"))
    event = dict(schema_version=1, site="writing", event_type="completed", span_kind="workflow",
                 agent_name="writing-service", operation="task_admit", source_revision=data["version"],
                 evidence_mode="controlled_offline", occurred_at=due.isoformat(), sequence=1,
                 event_id="3"*32, run_id="4"*32, trace_id="4"*32, span_id="5"*32,
                 session_id=data["session_id"], task_id=bundle["task_slots"][slot],
                 admission=dict(**assignment, task="revise", scope="section",
                                expected_artifact="stage_output", due_at=None, budget_version=None))
    response = client.post("/v1/events", json={"events":[event]}, headers={"Authorization":"Bearer fixture"})
    assert response.status_code == 200, response.text
    snapshot, refs = automatic_snapshot(manifest, due, path)
    assert len(refs) == len(snapshot.receipts) == 1
    assert snapshot.receipts[0].status == "running"
    rows = reconcile(manifest, snapshot)["stages"]
    assert sum(row["on_time"] for row in rows) == 0
