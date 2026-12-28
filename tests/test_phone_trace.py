from fastapi.testclient import TestClient


def test_phone_trace(tmp_path, monkeypatch):
    monkeypatch.setenv("EVAL_DB",str(tmp_path/"phone.db"))
    monkeypatch.setenv("EVAL_SERVICE_PROFILE","hub")
    monkeypatch.delenv("EVAL_AUTH_CONFIG",raising=False)
    from apps.api import main
    monkeypatch.setattr(main,"DB",str(tmp_path/"phone.db"))
    main.init()
    client = TestClient(main.app, headers={"X-Project":"phone-copilot"})
    url="/api/v1/phone/traces"
    body=dict(report_id="A",trace_id="T",checks={"trace_complete":True},
              spans=[dict(name="joint",span_id="1",duration_ms=0,parent_id=None,status="OK")])
    assert client.post(url,json=body).json()["duplicate"] is False
    assert client.post(url,json=body).json()["duplicate"] is True
    assert client.post(url,json=body|{"prompt":"secret"}).status_code == 422
    body["checks"]["trace_complete"]=False
    assert client.post(url,json=body).status_code == 409
    assert len(client.get(url+"?report_id=A").json())==1
    assert client.get(url+"?report_id=A",headers={"X-Project":"default"}).status_code==403
    monkeypatch.setenv("EVAL_SERVICE_PROFILE","writing")
    assert client.get(url+"?report_id=A").status_code==403
