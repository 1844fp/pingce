"""Two real local execution paths; no model calls or business writes."""
import uuid
from copy import deepcopy
from fastapi.testclient import TestClient
from apps.api import main, worker
from apps.api.agent_optimization import compare_optimization


def execute(client, dataset, target):
    response = client.post('/api/v1/runs', json={'name':'pilot acceptance',
        'dataset_id':dataset,'target_id':target,'timeout_seconds':15},
        headers={'Idempotency-Key':str(uuid.uuid4())})
    assert response.status_code == 201, response.text
    rid = response.json()['id']
    assert worker.work_once()
    report = client.get(f'/api/v1/runs/{rid}/report')
    assert report.status_code == 200, report.text
    assert report.json()['run']['status'] == 'COMPLETED'
    return report.json()['run']


def test_writing_pilot_observed_evidence_cannot_certify_model_quality(monkeypatch,tmp_path):
    monkeypatch.setattr(main,'DB',str(tmp_path/'writing-pilot.db'));main.init()
    client = TestClient(main.app)
    response = client.post('/api/v1/preparations',json={'suite':'observed-workflow'})
    assert response.status_code == 201,response.text
    p = response.json()
    run = execute(client,p['dataset_id'],p['baseline_target_id'])
    assert run['summary']['gate'] == 'NEEDS_REVIEW'
    assert all(r['output']['observer_evidence']['observer']=='dependency-wrapper' for r in run['results'])
    assert compare_optimization(run,run)['gate'] != 'PASS'
    missing = deepcopy(run);missing['results'].pop()
    assert compare_optimization(run,missing)['comparable'] is False


def test_finance_pilot_detects_regression_but_not_real_model_gain(monkeypatch,tmp_path):
    monkeypatch.setattr(main,'DB',str(tmp_path/'finance-pilot.db'));main.init()
    client=TestClient(main.app)
    template=client.get('/api/v1/templates/data-platform')
    assert template.status_code==200
    response=client.post('/api/v1/datasets',json=template.json())
    assert response.status_code==201,response.text
    dataset=response.json()['id']
    runs=[]
    for mode in ('regression','correct'):
        target=client.post('/api/v1/targets',json={'name':mode,'adapter':'data-platform-local','mode':mode,'revision':'offline-v1'})
        assert target.status_code==201,target.text
        runs.append(execute(client,dataset,target.json()['id']))
    assert runs[0]['summary']['gate']=='FAIL'
    assert runs[1]['summary']['gate']=='PASS'
    assert all(r['output']['usage']['modelCalls']==0 and r['output']['output']['read_only_query'] for run in runs for r in run['results'])
    comparison=compare_optimization(*runs)
    assert comparison['gate']!='PASS'
    assert not comparison['validated_improvement']
