import copy
import pytest
from scripts.analyze_writing_pilot import analyze


def sample():
    call={'stage':'defense','request_sha256':'a'*64,'status':'METERED','http_status':200,
          'elapsed_ms':5231,'usage':{'input':1754,'output':774,'cache':0,'reasoning':338,'total':2528}}
    return {'mode':'business','sent':1,'provider_calls':[call], 'stages':[
        {'stage':'defense','status':'BUSINESS_OR_PROVIDER_FAILURE','attempts':[call,{'status':'BLOCKED','reason':'INPUT_BYTES_LIMIT'}]},
        {'stage':'integrity','status':'EXECUTED_NEEDS_REVIEW','attempts':[]},
        {'stage':'revise','status':'BUSINESS_PRECONDITION_OR_CAPABILITY','attempts':[]}]}


def test_partial_success_is_not_a_provider_error_or_stage_completion():
    report=sample();before=copy.deepcopy(report);result=analyze(report)
    assert result['stages'][0]['normalized_state']=='PARTIAL_POLICY_BLOCK'
    assert result['stages'][1]['normalized_state']=='LOCAL_RULES_NEEDS_REVIEW'
    assert result['stages'][2]['normalized_state']=='BUSINESS_PRECONDITION'
    assert result['usage']['total']==2528 and result['peak_estimate_cny']=='0.009700'
    assert result['release_approval'] is False and report==before
    assert {'stage_preflight','partial_step_review','route_readiness','human_calibration'} <= {r['id'] for r in result['recommendations']}


@pytest.mark.parametrize('change',['count','duplicate','reasoning','negative','boolean','total'])
def test_unreliable_receipts_are_rejected(change):
    report=sample();u=report['provider_calls'][0]['usage']
    if change=='count':report['sent']=2
    if change=='duplicate':report['provider_calls']*=2;report['sent']=2
    if change=='reasoning':u['reasoning']=775
    if change=='negative':u['input']=-1
    if change=='boolean':u['input']=True
    if change=='total':u['total']=9999
    with pytest.raises(ValueError):analyze(report)


def test_unknown_usage_is_not_zero_or_semantic_pass():
    report=sample();report['provider_calls'][0]['usage']=None
    result=analyze(report)
    assert result['usage']['input'] is None and result['peak_estimate_cny'] is None
    assert result['semantic_quality']=='NEEDS_REVIEW'


def test_malformed_usage_is_explicitly_rejected():
    report=sample();report['provider_calls'][0]['usage']=['not-a-receipt']
    with pytest.raises(ValueError):analyze(report)


def test_failed_provider_receipt_cannot_be_promoted_to_model_output():
    report=sample();report['stages'][0].update(status='EXECUTED_NEEDS_REVIEW',attempts=[])
    report['provider_calls'][0].update(http_status=500,status='UNKNOWN_CHARGE')
    result=analyze(report)
    assert result['stages'][0]['normalized_state']=='UNRESOLVED_BUSINESS_OR_PROVIDER_FAILURE'
