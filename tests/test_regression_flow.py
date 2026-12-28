import uuid
from fastapi.testclient import TestClient
from apps.api.main import app
from apps.api.worker import work_once


def test_badcase_automatic_trace_recovery_and_recurrence():
    api=TestClient(app)
    def post(path,body):
        response=api.post('/api/v1/'+path,json=body,headers={'Idempotency-Key':uuid.uuid4().hex})
        assert response.status_code in (200,201), response.text
        return response.json()
    def execute(dataset,revision,mode):
        target=post('targets',dict(name='fixture',adapter='fixture',revision=revision,mode=mode))
        run=post('runs',dict(dataset_id=dataset,target_id=target['id'],name='controlled regression'))
        assert work_once()
        return run['id']
    dataset=post('datasets',dict(name='controlled',snapshot='frozen',cases=[
        dict(id='sample',input='sample',expected='pass',tags=['edge'])]))
    source=execute(dataset['id'],'fault','regression')
    decision=api.get('/api/v1/runs/'+source+'/decision-report').json()
    trace=api.get(decision['observations'][0]['evidence_url']).json()
    issue,=trace['issue_ids']
    path='/api/v1/badcases/'+issue
    history=api.get(path).json()['history']
    frozen=history[0]['dataset_id']
    assert post('runs/'+source+'/regression-dataset',{})['id']==frozen
    repair=execute(frozen,'repair','correct')
    assert api.get(path).json()['history'][-1]['state']=='REGRESSION_PASSED'
    target=api.get('/api/v1/runs/'+repair).json()['spec']['target_id']
    control=post('runs',dict(dataset_id=dataset['id'],target_id=target,name='control'))
    assert work_once()
    closure=dict(replay_run_id=repair,control_run_id=control['id'])
    assert api.post(path+'/close',json=closure).status_code==409
    assert api.post(path+'/triage',json=dict(owner='writing-quality',severity='medium',cause='workflow',action='validate output')).status_code==200
    assert api.post(path+'/close',json=closure).json()['state']=='CLOSED'
    execute(frozen,'relapse','regression')
    assert api.get(path).json()['history'][-1]['state']=='REOPENED'
    assert api.post(path+'/close',json=closure).status_code==409
    assert api.get(path,headers={'X-Project':'another'}).status_code==404
