from datetime import datetime, timezone
from secrets import token_hex

from fastapi.testclient import TestClient
from apps.api import main, paper_inbox
from apps.api.writing_event_receiver import create_app


def test_freeze_before_job_and_fail_closed_on_ambiguous_admission(tmp_path, monkeypatch):
    db = tmp_path / "inbox.db"
    monkeypatch.setattr(paper_inbox, "INBOX", db)
    client = TestClient(main.app)
    receiver = TestClient(create_app(db, "local"))
    now = lambda: datetime.now(timezone.utc).isoformat()
    session = token_hex(16)
    chapter = dict(chapter_key=token_hex(16), chapter_index=1, parts=2)
    spec = dict(session_id=session, run_id="paper", version="engine", stage="draft", producer_role="writing",
                evidence_mode="synthetic", due_at=now(), budget_cny_fen=0, rounds=["V1"], chapters=[chapter])

    def record(task, plan_id=None):
        trace, span = token_hex(16), token_hex(16)
        base = dict(schema_version=1, site="writing", session_id=session, source_revision="engine",
                    evidence_mode="controlled_offline", task_id=task, span_kind="workflow",
                    run_id=trace, trace_id=trace, span_id=span, operation="task_admit")
        start = dict(base, occurred_at=now(), event_type="started", event_id=token_hex(16), sequence=1)
        end = dict(base, occurred_at=now(), event_type="completed", event_id=token_hex(16), sequence=2,
                   admission=dict(stage="draft",role="writing",task="draft",expected_artifact="stage_output",
                                  scope="stage", due_at=None,budget_version=None))
        rows = [start,end]
        if plan_id:
            rows.append(dict(base,operation="writing_plan",span_id=token_hex(16),sequence=3,
                             event_type="completed",event_id=token_hex(16),occurred_at=now(),
                             writing_plan=dict(chapter,stage="draft",plan_id=plan_id, rounds=["V1"])))
        assert receiver.post("/v1/events",json={"events":rows},headers={"Authorization":"Bearer local"}).is_success

    record(token_hex(16))
    prefix = "/api/v1/writing-metrics/prospective-chapters"
    frozen = client.post(prefix,json=spec).json()
    url = f"{prefix}/{frozen['id']}/chapter-grid"
    assert frozen["body"]["planned_coordinates"] == 2
    assert client.post(url,json={"as_of":now()}).status_code == 422
    selected = token_hex(16)
    record(selected,frozen["body"]["plan_id"])
    response = client.post(url,json={"as_of":now()})
    assert response.status_code == 201, response.text
    grid = response.json()["body"]
    assert grid["task_id"] == selected and grid["planned_coordinates"] == 2
    assert grid["observed_coordinates"] == 0 and grid["accepted_coordinates"] is None
    assert client.get("/api/v1/writing-metrics/chapter-grids/"+response.json()["id"]).is_success
    record(token_hex(16))
    assert client.post(url,json={"as_of":now()}).status_code == 422
