import hashlib
import json
import uuid

from fastapi.testclient import TestClient
import pytest

from apps.api import main, worker


@pytest.fixture
def live(monkeypatch, tmp_path):
    monkeypatch.setenv("EVAL_SERVICE_PROFILE", "hub")
    monkeypatch.delenv("EVAL_AUTH_CONFIG", raising=False)
    monkeypatch.delenv("EVAL_SAMPLE_PERCENT", raising=False)
    monkeypatch.setattr(main, "DB", str(tmp_path / "live.db"))
    main.init()
    with TestClient(main.app, base_url="http://testserver/api/v1/", headers={"X-Project":"sample-test"}) as client:
        ds=client.post("datasets",json=dict(name="fixture",snapshot="v1",cases=[
            dict(id="case",input={"sku":1},expected=3)])).json()
        yield client, dict(trace_id=uuid.uuid4().hex,dataset_id=ds["id"],case_id="case",
            input_sha256=hashlib.sha256(b'{"sku":1}').hexdigest(),duration_ms=75,
            response={"output":"SECRET-VALUE"},revision="r1")


def test_observation_idempotent_private_and_replay(live):
    api, row=live
    a=api.post("live/samples",json=row)
    assert a.status_code == 200,a.text
    body=a.json()
    assert body["status"]=="FAIL" and not body["release_approved"]
    assert api.post("live/samples",json=row).json()==body
    assert api.post("live/samples",json=dict(row,duration_ms=1)).status_code==409
    assert api.post("live/samples",json=row,headers={"X-Project":"other"}).status_code==404
    assert api.get("live/summary",headers={"X-Project":"other"}).json()["received"]==0
    with main.connection() as db:
        assert not any("SECRET-VALUE" in line for line in db.iterdump())
    target=api.post("targets",json=dict(name="demo",adapter="fixture",revision="r2")).json()
    from integrations.eval_client import EvalClient
    sdk=EvalClient(api)
    run=sdk.evaluate(body["regression_id"],target["id"],"test-run")
    assert sdk.evaluate(body["regression_id"],target["id"],"test-run")["id"]==run["id"]
    with pytest.raises(TimeoutError):
        sdk.wait(run["id"],timeout=0)
    assert worker.work_once()
    assert sdk.wait(run["id"])["summary"]["gate"]=="PASS"
    assert api.get("live/summary").json()["usage_missing"]==1


def test_input_version_scope_and_sampling(live,monkeypatch):
    api,row=live
    assert api.post("live/samples",json=dict(row,input_sha256="0"*64)).status_code==409
    assert api.post("live/samples",json=dict(row,score="PASS")).status_code==422
    monkeypatch.setenv("EVAL_SAMPLE_PERCENT","0")
    assert api.post("live/samples",json=row).json()["status"]=="SKIPPED"
    monkeypatch.setenv("EVAL_SAMPLE_PERCENT","100")
    assert api.post("live/samples",json=row).json()["status"]=="SKIPPED"
    from integrations.eval_client import EvalClient
    sdk=EvalClient(api)
    passed=sdk.observe(row["dataset_id"],"case",{"sku":1},{"output":3},
        revision="r2",trace_id=uuid.uuid4().hex,duration_ms=99,tokens=0)
    assert passed["status"]=="PASS" and passed["regression_id"] is None
    summary=api.get("live/summary").json()
    assert (summary["received"],summary["scored"],summary["p95_ms"],summary["usage_missing"])==(2,1,99,1)
    assert summary["release_approved"] is False


def test_malformed_response_and_scorer_failure(live,monkeypatch):
    api,row=live
    assert api.post("live/samples",json=dict(row,response={})).status_code==422
    def broken(*args):
        raise RuntimeError("private")
    monkeypatch.setattr(worker,"score",broken)
    receipt=api.post("live/samples",json=row).json()
    assert receipt["status"]=="ERROR" and receipt["regression_id"] is None
    assert "private" not in str(receipt)
    assert not receipt["release_approved"]

def test_frozen_scorer_cannot_drift(live,monkeypatch):
    api,row=live
    frozen=api.post("live/samples",json=row).json()["regression_id"]
    target=api.post("targets",json=dict(name="demo",adapter="fixture",revision="r2")).json()
    monkeypatch.setattr(main,"evaluator_hash",lambda:"f"*64)
    response=api.post("runs",headers={"Idempotency-Key":"different-scorer"},
                      json=dict(dataset_id=frozen,target_id=target["id"],name="recheck"))
    assert response.status_code==409
    assert not worker.work_once()


def test_read_only_and_invalid_policy(live,monkeypatch):
    api,row=live
    monkeypatch.setenv("EVAL_SAMPLE_PERCENT","120")
    assert api.post("live/samples",json=row).status_code==503
    monkeypatch.setenv("EVAL_AUTH_CONFIG",json.dumps([{"projects":["sample-test"], "access":"read",
                         "sha256":hashlib.sha256(b"fake").hexdigest()}]))
    api.headers["Authorization"]="Bearer fake"
    assert api.post("live/samples",json=row).status_code==403
    assert api.get("live/summary").json()["received"]==0

