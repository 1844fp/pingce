import uuid
from fastapi.testclient import TestClient
from apps.api import main,worker


def test_real_finance_baseline_regression_and_reports(monkeypatch,tmp_path):
    monkeypatch.setattr(main,'DB',str(tmp_path/'data-loop.db'));main.init()
    client=TestClient(main.app)
    response=client.get('/api/v1/templates/data-platform')
    assert response.status_code==200,response.text
    dataset=client.post('/api/v1/datasets',json=response.json()).json()
    ids=[]
    for mode,gate in [('correct','PASS'),('regression','FAIL')]:
        target=client.post('/api/v1/targets',json={'name':mode,'adapter':'data-platform-local','mode':mode,'revision':'offline-v1'})
        assert target.status_code==201,target.text
        response=client.post('/api/v1/runs',headers={'Idempotency-Key':str(uuid.uuid4())},json={
            'name':mode,'dataset_id':dataset['id'],'target_id':target.json()['id'],'timeout_seconds':15})
        assert response.status_code==201,response.text
        rid=response.json()['id'];ids.append(rid)
        assert worker.work_once()
        report=client.get('/api/v1/runs/'+rid+'/report').json()
        assert report['run']['status']=='COMPLETED',report
        assert report['run']['summary']['gate']==gate,report
        assert report['run']['spec']['evaluator_version']=='data-platform-v1'
        assert all(r['output']['output']['read_only_query'] and r['output']['usage']['modelCalls']==0 for r in report['run']['results'])
    comparison=client.get('/api/v1/comparisons',params={'baseline':ids[0],'candidate':ids[1]}).json()
    assert comparison['new_failures']==5
    regression=client.post('/api/v1/runs/'+ids[1]+'/regression-dataset').json()
    assert len(regression['body']['cases'])==5 and regression['body']['cases'][0]['data_contract']


def test_invalid_data_contract_rejected_and_forbidden_action_fails(monkeypatch,tmp_path):
    monkeypatch.setattr(main,'DB',str(tmp_path/'data-validation.db'));main.init()
    client=TestClient(main.app)
    template=client.get('/api/v1/templates/data-platform').json()
    template['cases'][0]['data_contract']['decimal_tolerance']=.01
    assert client.post('/api/v1/datasets',json=template).status_code==422
    template=client.get('/api/v1/templates/data-platform').json()
    case=template['cases'][0]
    from integrations.data_platform.adapter import execute,get_manifest
    output=execute(case,{'target':{'adapter':'data-platform-local','mode':'correct','manifest':get_manifest()},'timeout_seconds':15})
    output['actions']=['database_write']
    assert worker.aggregate_scores(worker.score(case,output))=='FAIL'
