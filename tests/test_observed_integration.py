from fastapi.testclient import TestClient
from apps.api.main import app
from apps.api.worker import work_once
import uuid

def test_observed_queue_contract():
    c=TestClient(app)
    p=c.post('/api/v1/preparations',json={'suite':'observed-workflow'})
    assert p.status_code==201,p.text
    p=p.json()
    response=c.post('/api/v1/runs',json={'name':'observed integration','dataset_id':p['dataset_id'],'target_id':p['baseline_target_id'],'timeout_seconds':15},headers={'Idempotency-Key':str(uuid.uuid4())})
    assert response.status_code==201,response.text
    rid=response.json()['id']
    assert work_once()
    run=c.get('/api/v1/runs/'+rid).json()
    assert run['status']=='COMPLETED'
    assert run['summary']['failed']==0,run['results']
    assert run['summary']['gate']=='NEEDS_REVIEW'
    assert all(r['output']['observer_evidence']['observer']=='dependency-wrapper' for r in run['results'])
    assert c.get('/api/v1/agent-optimization',params={'baseline':rid,'candidate':rid},headers={'X-Project':'other'}).status_code==404
