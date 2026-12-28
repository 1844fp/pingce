"""Independent evidence-corruption probes; only isolated synthetic storage."""
import json
import uuid
import pytest
from fastapi.testclient import TestClient
from apps.api import main,worker
from apps.api.tool_gateway import create,invoke,ToolCall


@pytest.mark.parametrize('damaged_body',['null','[]','42'])
def test_malformed_journal_shape_returns_integrity_conflict(monkeypatch,tmp_path,damaged_body):
    monkeypatch.setattr(main,'DB',str(tmp_path/'review.db'));main.init()
    monkeypatch.delenv('EVAL_AUTH_CONFIG',raising=False)
    client=TestClient(main.app,raise_server_exceptions=False)
    ds=client.post('/api/v1/datasets',json={'name':'synthetic','snapshot':'s','cases':[{'id':'c','input':1,'expected':1}]}).json()
    target=client.post('/api/v1/targets',json={'name':'synthetic','adapter':'fixture','revision':'v'}).json()
    run=client.post('/api/v1/runs',json={'name':'synthetic','dataset_id':ds['id'],'target_id':target['id']},headers={'Idempotency-Key':str(uuid.uuid4())}).json()
    with main.connection() as db:
        db.execute("UPDATE runs SET status='RUNNING' WHERE id=?",(run['id'],))
        session=create(db,'default',run['id'],'c',0,60)
    with main.connection() as db:invoke(db,session['session_id'],'Bearer '+session['token'],ToolCall(tool='text.length',text='synthetic'))
    with main.connection() as db:db.execute('UPDATE gateway_events SET body=? WHERE session_id=?',(damaged_body,session['session_id']))
    assert client.get('/api/v1/tool-gateway/'+session['session_id']).status_code==409
