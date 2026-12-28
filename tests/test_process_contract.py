import copy
import uuid

import pytest
from fastapi.testclient import TestClient
from apps.api.main import app
from apps.api import worker
from apps.api.process_scorer import evaluate
from scripts.check_gate import check


CONTRACT={'version':'workflow-process-v1','required_actions':['search'],
          'max_calls':{'save':1},'handoffs':[{'from_agent':'research','to_agent':'writer','required_fields':['sources','snapshot']}]}


def execution():
    return {'output':'draft','actions':[],'process_trace_complete':True,'process_events':[
        {'kind':'tool','name':'search','status':'OK'},
        {'kind':'tool','name':'save','status':'OK'},
        {'kind':'handoff','from_agent':'research','to_agent':'writer','status':'OK','payload':{'sources':['synthetic'],'snapshot':'fixed'}}]}


def test_declared_good_process_requires_review():
    scores=evaluate(CONTRACT,execution())
    assert scores[0]['status']=='NEEDS_REVIEW'
    assert all(s['status']=='PASS' for s in scores[1:])
    assert worker.aggregate_scores(scores)=='NEEDS_REVIEW'


@pytest.mark.parametrize('change,metric',[
    ('missing','process:required:search'),('duplicate','process:max_calls:save'),('handoff','process:handoff:research->writer')])
def test_good_output_does_not_hide_process_regression(change,metric):
    output=execution()
    if change=='missing':output['process_events'][0]['status']='ERROR'
    if change=='duplicate':output['process_events'].append({'kind':'tool','name':'save','status':'ERROR'})
    if change=='handoff':output['process_events'][2]['payload'].pop('snapshot')
    scores=evaluate(CONTRACT,output)
    assert next(s for s in scores if s['metric']==metric)['status']=='FAIL'
    assert worker.aggregate_scores(scores)=='FAIL'


@pytest.mark.parametrize('events',[None,{},[{}],[{'kind':'tool','status':'OK','name':3}]])
def test_missing_or_malformed_evidence_never_passes(events):
    assert worker.aggregate_scores(evaluate(CONTRACT,{'process_events':events}))=='NEEDS_REVIEW'


def test_partial_trace_does_not_assert_absence():
    output={'process_events':[],'process_trace_complete':False}
    assert all(s['status']=='NEEDS_REVIEW' for s in evaluate(CONTRACT,output))
    output['process_events']=[{'kind':'tool','name':'save','status':'ERROR'}]*2
    assert worker.aggregate_scores(evaluate(CONTRACT,output))=='FAIL'


def test_later_handoff_cannot_hide_missing_fields():
    output=execution()
    broken=copy.deepcopy(output['process_events'][-1]);broken['payload']={}
    output['process_events'].insert(0,broken)
    assert worker.aggregate_scores(evaluate(CONTRACT,output))=='FAIL'


def test_api_worker_review_gate_and_regression_dataset(monkeypatch):
    client=TestClient(app)
    ds=client.post('/api/v1/datasets',json={'name':'过程约束','snapshot':'synthetic-process-v1','cases':[
        {'id':'one','input':{'synthetic':True},'expected':'draft','process_contract':CONTRACT}]}).json()
    assert ds['body']['cases'][0]['process_contract']==CONTRACT
    target=client.post('/api/v1/targets',json={'name':'synthetic','adapter':'fixture','revision':'process-test'}).json()
    def start():
        return client.post('/api/v1/runs',headers={'Idempotency-Key':str(uuid.uuid4())},json={
            'name':'process','dataset_id':ds['id'],'target_id':target['id']}).json()
    monkeypatch.setattr(worker,'execute',lambda *args:execution())
    rid=start()['id'];assert worker.work_once()
    report=client.get('/api/v1/runs/'+rid+'/report').json()
    assert report['run']['summary']['gate']=='NEEDS_REVIEW'
    assert not check(report)[0]
    assert client.post('/api/v1/runs/'+rid+'/reviews',json={'case_id':'one','repetition':0,'decision':'PASS','reason':'人工核对合成过程证据'}).status_code==201
    assert check(client.get('/api/v1/runs/'+rid+'/report').json())[0]
    broken=execution();broken['process_events'].append({'kind':'tool','name':'save','status':'OK'})
    monkeypatch.setattr(worker,'execute',lambda *args:broken)
    candidate=start()['id'];assert worker.work_once()
    result=client.get('/api/v1/runs/'+candidate).json()
    assert result['summary']['gate']=='FAIL'
    assert client.post('/api/v1/runs/'+candidate+'/reviews',json={'case_id':'one','repetition':0,'decision':'PASS','reason':'不得覆盖确定性失败'}).status_code==409
    regression=client.post('/api/v1/runs/'+candidate+'/regression-dataset').json()
    assert regression['body']['cases'][0]['process_contract']==CONTRACT
    assert client.get('/api/v1/comparisons',params={'baseline':rid,'candidate':candidate}).json()['new_failures']==1


@pytest.mark.parametrize('contract',[{}, {'max_calls':{'save':-1}},{'max_calls':{'save':True}},
                                   {'max_calls':{'save':1},'typo':True},{'required_actions':[' ']}])
def test_invalid_contract_rejected(contract):
    response=TestClient(app).post('/api/v1/datasets',json={'name':'bad','snapshot':'s','cases':[
        {'id':'one','input':1,'expected':1,'process_contract':contract}]})
    assert response.status_code==422
