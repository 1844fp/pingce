import json
import uuid
import pytest
from fastapi.testclient import TestClient
from apps.api import main,worker
from apps.api.tool_gateway import create,read,close,ToolCall,invoke


@pytest.fixture
def client(monkeypatch,tmp_path):
    monkeypatch.setattr(main,'DB',str(tmp_path/'gateway.db'))
    monkeypatch.setenv('EVAL_ALLOWED_HOSTS','127.0.0.1')
    monkeypatch.delenv('EVAL_AUTH_CONFIG',raising=False)
    main.init()
    return TestClient(main.app)


def plan(client):
    ds=client.post('/api/v1/datasets',json={'name':'gateway','snapshot':'synthetic','cases':[{
        'id':'one','input':'synthetic','expected':42,'process_contract':{
            'required_actions':['text.sha256'],'max_calls':{'text.length':1}}}]}).json()
    target=client.post('/api/v1/targets',json={'name':'gateway','adapter':'http','url':'http://127.0.0.1/test',
        'revision':'1','tool_gateway':True})
    assert target.status_code==201,target.text
    return client.post('/api/v1/runs',json={'name':'gateway','dataset_id':ds['id'],'target_id':target.json()['id']},headers={'Idempotency-Key':str(uuid.uuid4())}).json()


def opened(client):
    run=plan(client)
    with main.connection() as db:
        db.execute("UPDATE runs SET status='RUNNING' WHERE id=?",(run['id'],))
        session=create(db,'default',run['id'],'one',0,60)
    return run,session


@pytest.mark.parametrize('mode,expected',[('good','NEEDS_REVIEW'),('missing','FAIL'),('duplicate','FAIL')])
def test_worker_uses_server_records_instead_of_self_claims(client,monkeypatch,mode,expected):
    run=plan(client);captured=[]
    def target(case,spec):
        cap=spec['_gateway_context'];captured.append(cap)
        def call(tool):
            response=client.post('/api/v1/tool-gateway/'+cap['calls_url'].split('/')[-2]+'/calls',
                headers={'Authorization':cap['authorization']},json={'tool':tool,'text':'synthetic'})
            assert response.status_code==200,response.text
        if mode!='missing':call('text.sha256')
        call('text.length')
        if mode=='duplicate':call('text.length')
        return {'output':42,'actions':[],'process_trace_complete':True,
                'process_events':[{'kind':'tool','name':'text.sha256','status':'OK'}],
                'echoed_credential':cap['authorization']}
    monkeypatch.setattr(worker,'execute',target)
    assert worker.work_once()
    report=client.get('/api/v1/runs/'+run['id']+'/report').json()
    assert report['run']['summary']['gate']==expected,report
    result=report['run']['results'][0]
    assert result['gateway']['complete'] and result['gateway']['status']=='CLOSED'
    assert any(s['metric'].startswith('gateway:required:') for s in result['scores'])
    token=captured[0]['authorization'][7:]
    assert token not in json.dumps(report)
    assert '[REDACTED]' in result['output']['echoed_credential']
    assert client.post(captured[0]['calls_url'].removeprefix('http://127.0.0.1:8765'),
        headers={'Authorization':captured[0]['authorization']},json={'tool':'text.sha256','text':'late'}).status_code==409
    assert client.get('/api/v1/tool-gateway/'+result['gateway']['session_id'],headers={'X-Project':'other'}).status_code==404


def test_capability_cannot_be_swapped_and_cancel_stops_calls(client):
    run,a=opened(client);_,b=opened(client)
    path='/api/v1/tool-gateway/'+a['session_id']+'/calls';body={'tool':'text.length','text':'abc'}
    assert client.post(path,json=body).status_code==401
    assert client.post(path,headers={'Authorization':'Bearer '+b['token']},json=body).status_code==401
    good=client.post(path,headers={'Authorization':'Bearer '+a['token']},json=body)
    assert good.json()['output']==3
    client.post('/api/v1/runs/'+run['id']+'/cancel')
    assert client.post(path,headers={'Authorization':'Bearer '+a['token']},json=body).status_code==409
    with main.connection() as db:evidence=close(db,a['session_id'],'default',True)
    assert not evidence['complete'] and len(evidence['events'])==1


def test_unknown_tool_payload_and_expiry_rejected(client):
    _,session=opened(client);path='/api/v1/tool-gateway/'+session['session_id']+'/calls'
    headers={'Authorization':'Bearer '+session['token']}
    assert client.post(path,headers=headers,json={'tool':'shell','text':'x'}).status_code==422
    assert client.post(path,headers=headers,json={'tool':'text.length','text':'x','command':'x'}).status_code==422
    assert client.post(path,headers=headers,json={'tool':'text.length','text':'x'*100001}).status_code==422
    with main.connection() as db:db.execute('UPDATE gateway_sessions SET expires=0 WHERE id=?',(session['session_id'],))
    assert client.post(path,headers=headers,json={'tool':'text.length','text':'x'}).status_code==409


def test_integrity_and_recovery(client):
    run,session=opened(client)
    with main.connection() as db:invoke(db,session['session_id'],'Bearer '+session['token'],ToolCall(tool='text.sha256',text='sensitive-synthetic'))
    worker.recover()
    with main.connection() as db:
        evidence=read(db,session['session_id'],'default')
        assert evidence['status']=='CLOSED' and not evidence['complete']
        assert 'sensitive-synthetic' not in json.dumps(evidence)
        db.execute("UPDATE gateway_events SET body='{}' WHERE session_id=?",(session['session_id'],))
    assert client.get('/api/v1/tool-gateway/'+session['session_id']).status_code==409


def test_gateway_only_for_explicit_http_target(client):
    assert client.post('/api/v1/targets',json={'name':'invalid','adapter':'fixture','revision':'1','tool_gateway':True}).status_code==422


def test_gateway_limit_and_sealed_tail_deletion(client):
    _,session=opened(client)
    for _ in range(100):
        with main.connection() as db:invoke(db,session['session_id'],'Bearer '+session['token'],ToolCall(tool='text.length',text='x'))
    with pytest.raises(Exception) as error:
        with main.connection() as db:invoke(db,session['session_id'],'Bearer '+session['token'],ToolCall(tool='text.length',text='x'))
    assert error.value.status_code==429
    with main.connection() as db:
        assert len(close(db,session['session_id'],'default',True)['events'])==100
        db.execute('DELETE FROM gateway_events WHERE session_id=? AND ordinal=100',(session['session_id'],))
    assert client.get('/api/v1/tool-gateway/'+session['session_id']).status_code==409


def test_backup_restore_preserves_receipts_but_revokes_incomplete_run(client,monkeypatch,tmp_path):
    from scripts.backup_database import snapshot
    run,session=opened(client)
    with main.connection() as db:invoke(db,session['session_id'],'Bearer '+session['token'],ToolCall(tool='text.length',text='synthetic'))
    source=main.DB;backup=tmp_path/'backup.db';restored=tmp_path/'restored.db'
    snapshot(source,backup);snapshot(backup,restored,restore=True)
    monkeypatch.setattr(main,'DB',str(restored))
    worker.recover()
    evidence=client.get('/api/v1/tool-gateway/'+session['session_id']).json()
    assert len(evidence['events'])==1 and evidence['status']=='CLOSED' and not evidence['complete']
    assert client.post('/api/v1/tool-gateway/'+session['session_id']+'/calls',headers={'Authorization':'Bearer '+session['token']},
        json={'tool':'text.length','text':'late'}).status_code==409


def test_call_capability_auth_is_separate_from_service_auth(client,monkeypatch,tmp_path):
    import hashlib
    _,session=opened(client)
    monkeypatch.setenv('EVAL_AUTH_CONFIG',json.dumps([{'sha256':hashlib.sha256(b'service').hexdigest(),'projects':['default'],'access':'read'}]))
    path='/api/v1/tool-gateway/'+session['session_id']+'/calls'
    assert client.post(path,headers={'Authorization':'Bearer '+session['token']},json={'tool':'text.length','text':'x'}).status_code==200
    assert client.get('/api/v1/tool-gateway/'+session['session_id']).status_code==401
    assert client.get('/api/v1/tool-gateway/'+session['session_id'],headers={'Authorization':'Bearer service'}).status_code==200
