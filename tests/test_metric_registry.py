from fastapi import FastAPI
from fastapi.testclient import TestClient
from apps.api.metric_registry import router

app=FastAPI()
app.include_router(router)
client=TestClient(app)


def test_site_registry_and_freeze(monkeypatch):
    base='/api/v1/metric-registry'
    writing=client.get(base+'/writing/v1').json()
    data=client.get(base+'/data/v1').json()
    assert writing['sha256']=='9a04891262146472d900d7c41554b2779e01410cd4f261ea17409252ab944223'
    assert data['sha256']=='9c7110394fd2a15752fc3810b4632d687716c093f5c4e8780bc8e124db3c8da7'
    assert all(m['denominator'] and m['required_evidence'] and m['missing']=='UNKNOWN'
               for m in writing['metrics']+data['metrics'])
    assert client.get(base+'/writing/v2').status_code==404
    monkeypatch.setenv('EVAL_SERVICE_PROFILE','writing')
    assert client.get(base+'/data/v1').status_code==404


def test_calibration_binding_routing_and_no_execution():
    path='/api/v1/metric-registry/writing/v1'
    digest=client.get(path).json()['sha256']
    h='a'*64
    data=dict(metric='citation_support',dataset_sha256=h,evaluator_sha256=h,evidence={'claims':h})
    def post(**change):
        return client.post(path+'/route',json=data|change)
    assert post().json()['route']=='abstain'
    data['evidence']['source_pages']=h
    assert post().json()['route']=='human'
    cal=dict(evidence_sha256=h,registry_sha256=digest,dataset_sha256=h,evaluator_sha256=h,
             paired=30,agreed=27,independent=True,metric=data['metric'])
    data.update(model_enabled=True,calibration=cal)
    result=post().json()
    assert (result['route'],result['score'],result['model_calls'],result['release_approved'])==('model',None,0,False)
    assert post(disputed=True).json()['route']=='human'
    for changes in ({'metric':'argument_quality'},{'agreed':26},{'independent':False},{'dataset_sha256':'f'*64}):
        assert post(calibration=cal|changes).json()['route']=='human'
    assert post(calibration=cal|{'agreed':31}).status_code==422
    assert post(metric='completion_rate',evidence={'manifest':h,'acceptance':h}).json()['route']=='rule'


def test_hybrid_receipt_aggregation():
    path='/api/v1/metric-registry/writing/v1'
    registry=client.get(path).json()['sha256']
    a,b='a'*64,'b'*64
    common=dict(metric='citation_support',registry_sha256=registry,dataset_sha256=a,evaluator_sha256=b)
    calibration=dict(common,evidence_sha256=b,paired=30,agreed=29,independent=True)
    receipt=dict(common,artifact_sha256=a,receipt_sha256=b,cited_sha256=[a,b])
    data=dict(metric='citation_support',artifact_sha256=a,dataset_sha256=a,evaluator_sha256=b,
              evidence={'claims':a,'source_pages':b},calibration=calibration,model_enabled=True,
              rule=dict(receipt,result='pass'),judge=dict(receipt,status='scored',anchor=2))
    def post(**changes):
        return client.post(path+'/decision',json=data|changes)
    assert post().json()['state']=='provisional'
    assert post().json()['release_approved'] is False
    assert post(rule=dict(receipt,result='redline')).json()['state']=='veto'
    assert post(judge=dict(receipt,status='refused')).json()['reason']=='judge_refused'
    assert post(calibration=dict(calibration,independent=False)).json()['state']=='human'
    assert post(judge=dict(receipt,status='scored',anchor=2,cited_sha256=[a])).json()['reason']=='judge_citations_incomplete'
    assert post(judge=dict(receipt,status='scored',anchor=2,artifact_sha256=b)).status_code==422


def test_persist_trace_overlay_rejects_wrong_hash_and_preserves_run():
    from uuid import uuid4
    from apps.api.main import app as main_app
    from apps.api.worker import work_once
    main_client=TestClient(main_app)
    dataset=main_client.post('/api/v1/datasets',json=main_client.get('/api/v1/templates/yanxu-writing').json()).json()
    target=main_client.post('/api/v1/targets',json=dict(name='覆盖层测试',adapter='yanxu-local',
        revision='offline-v1',mode='correct')).json()
    run=main_client.post('/api/v1/runs',json=dict(name='离线',dataset_id=dataset['id'],target_id=target['id']),
        headers={'Idempotency-Key':str(uuid4())}).json()
    assert work_once()
    url='/api/v1/runs/'+run['id']
    original=main_client.get(url).json()
    result=original['results'][0]
    route=f"/api/v1/metric-registry/writing/v1/runs/{run['id']}/traces/{result['trace_id']}/decisions"
    meta=client.get(route).json()
    binding=meta['binding']
    scope={k:binding[k] for k in ('dataset_sha256','evaluator_sha256','artifact_sha256')}
    h='1'*64
    common=dict(**scope,metric='citation_support')
    rule=dict(**common,registry_sha256=meta['registry_sha256'],receipt_sha256=h,cited_sha256=[h],result='redline')
    request=dict(**common,evidence={'claims':h,'source_pages':h},rule=rule)
    invalid=dict(request,artifact_sha256=h,rule=dict(rule,artifact_sha256=h))
    assert client.post(route,json=invalid).status_code==422
    first=client.post(route,json=request)
    assert first.status_code==201,first.text
    assert client.post(route,json=request).json()==first.json()
    assert client.post(route,json=dict(request,rule=dict(rule,result='pass'))).status_code==409
    assert client.get(route).json()['overlays']==[first.json()]
    assert client.get(route,headers={'X-Project':'other'}).status_code==404
    assert main_client.get(url).json()['results']==original['results']
