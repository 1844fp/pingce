from fastapi.testclient import TestClient
from apps.api.main import app


def test_comparison_binds_manifests_and_respects_coverage():
    client=TestClient(app)
    base='/api/v1/writing-metrics'
    at='2026-11-27T00:00:00Z'
    def save(version,input_tokens,*,complete=True,agent='writer',cohort='a'*64):
        task=dict(task_id='task-'+version,logical_slot='chapter-one',stage='draft',agent=agent,due_at=at)
        manifest=client.post(base+'/manifests',json=dict(run_id=version,version=version,
            evidence_mode='synthetic',cohort=cohort,tasks=[task])).json()['id']
        attempts=[dict(kind='model',name='model',attempt_id='a',input_tokens=input_tokens,output_tokens=3,
                       elapsed_ms=input_tokens),dict(kind='tool',name='search',attempt_id='b',
                       success=True,correct=(version=='old'),elapsed_ms=10)]
        receipt=dict(task_id=task['task_id'],status='completed',evidence_ref='test',accepted_at=at,
                     attempts=attempts,attempts_complete=complete)
        return client.post(f'{base}/manifests/{manifest}/snapshots',json=dict(as_of=at,receipts=[receipt])).json()['id']
    def difference(a,b,project='default'):
        return client.get(base+'/snapshot-comparison',params=dict(baseline=a,candidate=b),
                          headers={'X-Project':project})
    old=save('old',10)
    new=save('new',6)
    report=difference(old,new).json()
    stage=report['stages'][0]
    assert not report['release_approved']
    assert stage['metrics']['input_tokens']==dict(before=10,after=6,delta=-4)
    assert stage['metrics']['model_p95_ms']['delta']==-4
    assert stage['metrics']['completion_rate']['delta']==0
    assert stage['tools']['search']['correct']['delta']==-1
    partial=difference(old,save('partial',7,complete=False)).json()['stages'][0]
    assert partial['metrics']['input_tokens']['delta'] is None
    assert partial['tools']['search']['success']['delta'] is None
    assert difference(old,save('swapped',3,agent='reviewer')).status_code==422
    assert difference(old,save('other',3,cohort='b'*64)).status_code==422
    assert difference(old,new,'other').status_code==404
