import json
import sqlite3
import uuid
import pytest
from fastapi.testclient import TestClient
from apps.api import main
from scripts.split_instances import split


def test_history_split_preserves_frozen_specs_and_source(monkeypatch,tmp_path):
    source=tmp_path/'original.db'
    monkeypatch.setenv('EVAL_SERVICE_PROFILE','hub');monkeypatch.setenv('EVAL_ALLOWED_HOSTS','127.0.0.1')
    monkeypatch.setattr(main,'DB',str(source));main.init();client=TestClient(main.app)
    records={}
    for site,template in [('writing','yanxu-writing'),('data','data-platform')]:
        dataset=client.post('/api/v1/datasets',json=client.get('/api/v1/templates/'+template).json()).json()
        target=client.post('/api/v1/targets',json={'name':site,'adapter':'http','url':'http://127.0.0.1/fixed','revision':'1'}).json()
        run=client.post('/api/v1/runs',json={'name':site,'dataset_id':dataset['id'],'target_id':target['id']},headers={'Idempotency-Key':str(uuid.uuid4())}).json()
        with main.connection() as db:records[site]=(run['id'],db.execute('SELECT spec FROM runs WHERE id=?',(run['id'],)).fetchone()[0])
    before=source.read_bytes()
    destination=tmp_path/'deployment';result=split(source,destination)
    assert source.read_bytes()==before
    for site in records:
        with sqlite3.connect(destination/'instances'/site/'evaluation.db') as db:
            assert db.execute('SELECT profile FROM instance_identity').fetchone()[0]==site
            row=db.execute('SELECT id,spec,status FROM runs').fetchone()
            assert row[:2]==records[site] and row[2]=='ERROR'
            assert db.execute('SELECT count(*) FROM runs').fetchone()[0]==1
            assert db.execute('SELECT action FROM audit_events').fetchone()[0]=='instance.history_imported'
            assert db.execute('PRAGMA foreign_key_check').fetchall()==[]
    with pytest.raises(FileExistsError):split(source,destination)
