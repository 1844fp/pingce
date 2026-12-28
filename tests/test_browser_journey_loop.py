import copy
import uuid
import pytest
from fastapi.testclient import TestClient
from apps.api import main,worker
from integrations.yanxu.browser_adapter import execute,get_manifest


def test_browser_source_drift_and_operation_rejected():
    manifest=get_manifest()
    target={'adapter':'yanxu-browser','mode':'correct','manifest':manifest}
    with pytest.raises(ValueError,match='fixed synthetic'):
        execute({'input':{'operation':'arbitrary'}},{'target':target})
    altered=copy.deepcopy(target);altered['manifest']['version']='changed'
    with pytest.raises(ValueError,match='source drift'):
        execute({'input':{'operation':'offline_browser_journey'}},{'target':altered})


def test_real_browser_journey_via_api_worker_report(monkeypatch,tmp_path):
    monkeypatch.setattr(main,'DB',str(tmp_path/'browser-loop.db'));main.init()
    client=TestClient(main.app)
    template=client.get('/api/v1/templates/yanxu-writing?suite=browser')
    assert template.status_code==200
    ds=client.post('/api/v1/datasets',json=template.json()).json()
    target=client.post('/api/v1/targets',json={'name':'网页合成验收','adapter':'yanxu-browser','revision':'browser-offline-v1','mode':'correct'})
    assert target.status_code==201,target.text
    run=client.post('/api/v1/runs',headers={'Idempotency-Key':str(uuid.uuid4())},json={
        'name':'网页API验收','dataset_id':ds['id'],'target_id':target.json()['id'],'timeout_seconds':60}).json()
    assert worker.work_once()
    report=client.get('/api/v1/runs/'+run['id']+'/report').json()
    assert report['run']['status']=='COMPLETED',report
    assert report['run']['summary']['gate']=='NEEDS_REVIEW',report
    assert report['run']['summary']['failed']==0
    result=report['run']['results'][0]
    assert result['output']['output']['checks_completed']==10
    assert result['output']['usage']['modelCalls']==0
    assert any(s['metric']=='writing_quality' and s['status']=='NEEDS_REVIEW' for s in result['scores'])
