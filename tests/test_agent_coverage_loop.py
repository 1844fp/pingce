import uuid
from fastapi.testclient import TestClient
from apps.api.main import app
from apps.api.worker import work_once
from apps.api.writing_agent_coverage import registry_status
from integrations.yanxu.agent_adapter import template, BEHAVIOR_SCENARIOS

client=TestClient(app)


def test_actual_business_registry_matches_catalog():
    current, agents, error=registry_status()
    assert current, (agents,error)


def test_all_tasks_diagnostic_execution_feedback_and_coverage():
    prepared=client.post('/api/v1/preparations',json={'suite':'agents'})
    assert prepared.status_code==201,prepared.text
    prepared=prepared.json()
    response=client.post('/api/v1/runs',json={'name':'Agent coverage diagnostic',
        'dataset_id':prepared['dataset_id'],'target_id':prepared['baseline_target_id'],
        'max_calls':500},headers={'Idempotency-Key':str(uuid.uuid4())})
    assert response.status_code==201,response.text
    rid=response.json()['id']
    assert work_once()
    run=client.get('/api/v1/runs/'+rid).json()
    assert run['status']=='COMPLETED'
    assert run['summary']['coverage_complete']
    assert run['summary']['passed']==0
    scenarios={c['id']:c['input']['scenario'] for c in template()['cases']}
    for row in run['results']:
        should_fail=scenarios[row['case_id']] in ({'invalid'} | (set(BEHAVIOR_SCENARIOS)-{'missing_trace'}))
        assert row['status']==('FAIL' if should_fail else 'NEEDS_REVIEW'),row
    feedback=client.get(f'/api/v1/runs/{rid}/agent-feedback').json()
    assert len(feedback['agents'])==10
    assert feedback['evidence_mode']=='synthetic'
    assert all(a['optimization_proposals'] for a in feedback['agents'])
    coverage=client.get('/api/v1/writing-agent-coverage').json()
    assert coverage['latest_run_id']==rid
    assert coverage['source_catalog_current']
    assert coverage['verified_cases']==coverage['configured_cases']
    assert all(t['configured_cases']==t['executed_cases'] for a in coverage['agents'] for t in a['tasks'])
    assert client.get(f'/api/v1/runs/{rid}/agent-feedback',headers={'X-Project':'other'}).status_code==404
    assert client.get(f'/api/v1/runs/{rid}/report').json()['agent_feedback']['run_id']==rid


def test_agent_contracts_rejected_before_execution():
    data=template()
    data['cases'][0]['input']['behavior_contract']['max_total_calls']='unlimited'
    assert client.post('/api/v1/datasets',json=data).status_code==422
    data=template()
    data['cases'][0]['input']['quality_constraints']={'required_terms':12}
    assert client.post('/api/v1/datasets',json=data).status_code==422


def test_data_site_cannot_access_agent_templates(monkeypatch):
    monkeypatch.setenv('EVAL_SERVICE_PROFILE','data')
    assert client.get('/api/v1/writing-agent-coverage').status_code==404
    assert client.get('/api/v1/templates/yanxu-writing?suite=agents').status_code==404
    assert client.post('/api/v1/targets',json={'name':'blocked','adapter':'yanxu-agent-offline','revision':'1'}).status_code==422


def test_unavailable_source_invalidates_coverage(monkeypatch):
    from apps.api import writing_agent_coverage
    def unavailable():raise FileNotFoundError('source unavailable')
    monkeypatch.setattr(writing_agent_coverage,'get_manifest',unavailable)
    coverage=client.get('/api/v1/writing-agent-coverage')
    assert coverage.status_code==200
    assert coverage.json()['source_catalog_current'] is False
    assert coverage.json()['latest_run_id'] is None
