from fastapi.testclient import TestClient
from apps.api.writing_event_receiver import create_app

def test_auth_idempotence_and_conflict(tmp_path):
    c=TestClient(create_app(tmp_path/'events.db','private'))
    e=dict(schema_version=1,site='writing',event_type='started',span_kind='workflow',agent_name='writing-service',operation='perform_stage',source_revision='rev',evidence_mode='controlled_offline',occurred_at='2026-11-24T00:00:00Z',sequence=1,event_id='1'*32,run_id='2'*32,trace_id='2'*32,span_id='3'*32)
    assert c.post('/v1/events',json={'events':[e]}).status_code==401
    headers={'Authorization':'Bearer private'}
    assert c.post('/v1/events',json={'events':[e]},headers=headers).json()['accepted']==1
    assert c.post('/v1/events',json={'events':[e]},headers=headers).json()['duplicates']==1
    e['sequence']=2
    assert c.post('/v1/events',json={'events':[e]},headers=headers).status_code==409
    e['site']='data'
    assert c.post('/v1/events',json={'events':[e]},headers=headers).status_code==422
