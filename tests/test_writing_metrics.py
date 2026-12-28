from copy import deepcopy
from apps.api.writing_metrics import aggregate_metrics


def sample():
    return dict(event_id='e',task_id='t',task_version='1',evidence_mode='synthetic',accepted=True,due=True,status='COMPLETED',acceptance_pass=True,had_exception=False,accepted_ms=0,terminal_ms=100,
        tools=[{'attempt_id':'a','correct':True}],tool_trace_complete=True,
        rag={'ranking':['A','A'],'qrels':{'A':1,'B':1},'labels_complete':True},claims=[True,True],
        usage=[dict(attempt_id='a',input_tokens=100,cached_tokens=0,output_tokens=50,input_price='1',cached_price='0.1',output_price='2',price_unit=1000,currency='CNY',price_version='v1')],
        adoption={'exposed':True,'mature':True,'adopted':True},timing={'manual_seconds':60,'assisted_seconds':45,'quality_equal':True})


def metrics(rows):return aggregate_metrics(rows,{'k':2,'currency':'CNY'})['strata']['synthetic']['metrics']


def test_normal_dedup_and_exact_cost():
    r=sample();m=metrics([r,deepcopy(r)])
    assert m['recall_at_k']['value']==.5
    assert m['token_cost_per_task']['value']=='0.2'
    assert m['time_saving_rate']['value']==.25
    assert m['completion_rate']['denominator']==1


def test_failures_cancellation_missing_and_conflicts():
    rows=[sample() for _ in range(3)]
    for i,r in enumerate(rows):r.update(task_id=str(i),event_id=str(i),terminal_ms=(i+1)*100)
    rows[1].update(status='TIMEOUT',had_exception=True);rows[2].update(status='CANCELLED')
    assert metrics(rows)['completion_rate']['value']==1/3
    assert metrics(rows)['p95_latency_ms']['value']==300
    bad=deepcopy(rows[0]);bad['claims']=[None]
    assert metrics([bad])['answer_accuracy']['value'] is None
    assert metrics([rows[0],bad])['completion_rate']['status']=='NEEDS_REVIEW'


def test_na_unlabelled_and_immature():
    r=sample();r['rag']['qrels']={'A':0,'B':0};r['adoption']['mature']=False
    assert metrics([r])['ndcg_at_k']['status']=='NOT_APPLICABLE'
    assert metrics([r])['adoption_rate']['value'] is None
    del r['usage'][0]['price_version']
    assert metrics([r])['token_cost_per_task']['status']=='NEEDS_REVIEW'


def test_malformed_evidence_fails_closed():
    changes=[('accepted','true','completion_rate'),('due',1,'exception_rate'),
             ('terminal_ms',float('nan'),'p95_latency_ms'),('terminal_ms',True,'p95_latency_ms'),
             ('status','UNKNOWN','p95_latency_ms'),('tools',[None],'tool_accuracy'),
             ('claims',{},'answer_accuracy'),('usage',[],'token_cost_per_task'),
             ('adoption',{'exposed':1,'mature':True},'adoption_rate'),
             ('timing',{'manual_seconds':float('inf'),'assisted_seconds':2,'quality_equal':True},'time_saving_rate')]
    for field,value,metric in changes:
        r=sample();r[field]=value
        assert metrics([r])[metric]['status']=='NEEDS_REVIEW'
    r=sample();r.update(usage=[],no_model=True)
    assert metrics([r])['token_cost_per_task']['value']=='0'


def test_bad_envelope_rejected():
    import pytest
    with pytest.raises(ValueError):aggregate_metrics({}, {})
    with pytest.raises(ValueError):aggregate_metrics([], [])
    r=sample();r['task_id']=[]
    with pytest.raises(ValueError):metrics([r])
