import hashlib
import json
import sqlite3
import pytest
from apps.api.chapter_grid import GridRequest, chapter_grid
from apps.api.paper_metrics import Manifest


def test_digest_verified_grid_and_repair(tmp_path):
    path=tmp_path/'events.db'
    at='2026-11-27T12:00:00Z'
    def sha(s):
        return hashlib.sha256(s.encode()).hexdigest()
    ch=dict(chapter_key='1'*32,chapter_index=1,parts=2)
    plan_id=sha(json.dumps(['yanxu-writing-plan-v1','draft',[ch],['V1']],separators=(',',':')))[:32]
    task=dict(task_id='2'*32,stage='draft',agent='writing',due_at=at,plan_id=plan_id)
    manifest=Manifest(run_id='run',session_id='3'*32,version='engine',evidence_mode='synthetic',tasks=[task])
    request=GridRequest(as_of=at,task_id=task['task_id'])
    base=dict(task_id=task['task_id'],session_id=manifest.session_id,source_revision='engine',schema_version=1,
              evidence_mode='controlled_offline',trace_id='4'*32,occurred_at=at,event_type='completed',sequence=2)
    plan=dict(**ch,stage='draft',plan_id=plan_id,rounds=['V1'])
    step=dict(chapter_key=ch['chapter_key'],chapter_index=1,part=1,round='V1',plan_id=plan_id,stage='draft')
    events=[dict(operation='task_admit',admission=dict(stage='draft',role='writing')),
            dict(operation='writing_plan',writing_plan=plan)]
    for activity in ('write','repair',None):
        events.append(dict(operation='call_model',span_kind='model',usage={'input':3,'output':5},
                           writing_step=dict(step,activity=activity) if activity else None))
    def store(db,index,e):
        body=json.dumps(dict(base,event_id=str(index)*32,span_id=str(index)*32,**e))
        db.execute('insert into events values(?,?)',(body,sha(body)))
    with sqlite3.connect(path) as db:
        db.execute('create table events(body text,sha text)')
        for i,e in enumerate(events):
            store(db,i,e)
    result=chapter_grid(manifest,request,path)
    assert (result['planned_coordinates'],result['observed_coordinates'],result['accepted_coordinates'])==(2,1,None)
    assert [a['activity'] for a in result['coordinates'][0]['attempts']]==['write','repair']
    assert len(result['unscoped_attempts'])==1
    with sqlite3.connect(path) as db:
        db.execute("delete from events where json_extract(body,'$.operation')='writing_plan'")
        store(db,1,dict(operation='writing_plan',writing_plan=dict(plan,parts=1)))
    with pytest.raises(ValueError,match='digest mismatch'):
        chapter_grid(manifest,request,path)
