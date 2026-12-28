import json
import time
import uuid
import pytest
from fastapi.testclient import TestClient
from apps.api import main,worker


@pytest.mark.parametrize('site',['writing','data'])
def test_site_rejects_other_templates_targets_and_datasets(monkeypatch,tmp_path,site):
    monkeypatch.setenv('EVAL_SERVICE_PROFILE',site)
    monkeypatch.setattr(main,'DB',str(tmp_path/(site+'.db')));main.init()
    client=TestClient(main.app)
    assert client.get('/api/v1/health').json()['service_profile']==site
    other='templates/data-platform' if site=='writing' else 'templates/yanxu-writing'
    assert client.get('/api/v1/'+other).status_code==404
    adapter='data-platform-local' if site=='writing' else 'yanxu-local'
    assert client.post('/api/v1/targets',json={'name':'other','adapter':adapter,'revision':'1'}).status_code==422
    assert client.post('/api/v1/datasets',json={'name':'generic','snapshot':'s','cases':[{'id':'one','input':1,'expected':1}]}).status_code==422


def test_database_owner_prevents_accidental_shared_database(monkeypatch,tmp_path):
    monkeypatch.setattr(main,'DB',str(tmp_path/'owned.db'))
    monkeypatch.setenv('EVAL_SERVICE_PROFILE','writing');main.init()
    monkeypatch.setenv('EVAL_SERVICE_PROFILE','data')
    with pytest.raises(RuntimeError,match='另一个评测站点'):main.init()


def test_wrong_domain_history_hidden_and_never_dispatched(monkeypatch,tmp_path):
    monkeypatch.setenv('EVAL_SERVICE_PROFILE','writing')
    monkeypatch.setattr(main,'DB',str(tmp_path/'writing.db'));main.init()
    rid=str(uuid.uuid4());now=time.time()
    spec={'dataset':{'cases':[{'id':'one','evaluation':'data-platform-v1'}]},'target':{'adapter':'data-platform-local'},'repetitions':1}
    with main.connection() as db:db.execute('INSERT INTO runs VALUES(?,?,?,?,?,?,?,?,?,?)',
        (rid,'default','foreign',json.dumps(spec),'QUEUED',now,now,rid,'digest',None))
    client=TestClient(main.app)
    assert client.get('/api/v1/runs').json()==[]
    assert client.get('/api/v1/runs/'+rid).status_code==404
    assert client.post('/api/v1/runs/'+rid+'/cancel').status_code==404
    calls=[];monkeypatch.setattr(worker,'execute',lambda *args:calls.append(1))
    assert worker.work_once() and calls==[]
    with main.connection() as db:assert db.execute('SELECT status FROM runs WHERE id=?',(rid,)).fetchone()[0]=='ERROR'
