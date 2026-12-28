from fastapi.testclient import TestClient
import pytest
from apps.api.writing_event_receiver import create_app
import os
import json
import uuid
import hashlib
import time


def event(n=1, **changes):
    row=dict(schema_version=1,site='writing',event_type='started',span_kind='workflow',agent_name='writing-service',operation='perform_stage',source_revision='rev',evidence_mode='controlled_offline',occurred_at='2026-11-24T00:00:00Z',sequence=n,event_id=f'{n:032x}',run_id='2'*32,trace_id='2'*32,span_id='3'*32)
    return row | changes


@pytest.fixture
def post(tmp_path):
    client=TestClient(create_app(tmp_path/'audit.db','audit-only'))
    return lambda rows: client.post('/v1/events',json={'events':rows},headers={'Authorization':'Bearer audit-only'})


@pytest.mark.parametrize('field,value',[('agent_name','other'),('source_revision','other'),('parent_span_id','4'*32),('evidence_mode','business')])
def test_span_identity_is_immutable(post,field,value):
    assert post([event()]).status_code==200
    assert post([event(2,event_type='completed',**{field:value})]).status_code==409


def test_two_terminal_states_are_rejected(post):
    assert post([event(),event(2,event_type='completed')]).status_code==200
    assert post([event(3,event_type='failed')]).status_code==409


def test_terminal_before_start_arrival_is_allowed_with_valid_order(post):
    assert post([event(2,event_type='completed')]).status_code==200
    assert post([event()]).status_code==200


@pytest.mark.parametrize('usage',[{'input':True},{'output':-1},{'cache':'5'},{'input':2,'reasoning':False}])
def test_bad_usage_rejects_whole_batch_without_partial_insert(post,usage):
    assert post([event(),event(2,event_type='completed',usage=usage)]).status_code==422
    assert post([event()]).json()['accepted']==1


@pytest.mark.skipif(os.environ.get('EVAL_LIVE_AUDIT')!='1',reason='Explicit local service audit only')
def test_live_export_root_historical_parent_and_repeat(tmp_path,capsys):
    from scripts.export_writing_events import export
    from run import local_langfuse_environment
    from langfuse import Langfuse
    path=tmp_path/'live-audit.db'
    client=TestClient(create_app(path,'audit-only'))
    tid=uuid.uuid4().hex
    root=uuid.uuid4().hex
    child=uuid.uuid4().hex
    def submit(sid,parent):
        rows=[event(n,event_id=uuid.uuid4().hex,run_id=tid,trace_id=tid,span_id=sid,parent_span_id=parent,event_type=kind) for n,kind in [(1,'started'),(2,'completed')]]
        assert client.post('/v1/events',json={'events':rows},headers={'Authorization':'Bearer audit-only'}).status_code==200
    def run_export():
        export(path)
        return json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    submit(root,None)
    assert run_export()['spans_submitted']==1
    submit(child,root)
    assert run_export()['spans_submitted']==1
    assert run_export()['spans_submitted']==0
    env=local_langfuse_environment('writing');prefix='EVAL_WRITING_LANGFUSE_'
    lf=Langfuse(public_key=env[prefix+'PUBLIC_KEY'],secret_key=env[prefix+'SECRET_KEY'],base_url=env[prefix+'BASE_URL'],tracing_enabled=False)
    oid=lambda sid:hashlib.sha256((tid+sid).encode()).hexdigest()[:16]
    found={}
    try:
        for _ in range(10):
            rows=lf.api.observations.get_many(trace_id=tid,fields='core',limit=50,request_options={'max_retries':0,'timeout_in_seconds':5}).data
            found={r.id:r for r in rows}
            if oid(root) in found and oid(child) in found:break
            time.sleep(2)
        assert found[oid(root)].parent_observation_id is None
        assert found[oid(child)].parent_observation_id==oid(root)
        assert len(found)==2
    finally:lf.shutdown()
