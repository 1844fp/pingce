from integrations.observability import evaluators
from integrations.observability.promptfoo_provider import call_api


def test_absent_sdk_does_not_invent_measurement(monkeypatch):
    monkeypatch.setattr(evaluators,'status',lambda:{n:{'status':'NOT_INSTALLED','version':None} for n in ('deepeval','ragas')})
    for engine in ('deepeval','ragas'):
        result=evaluators.evaluate(engine,{})
        assert result['status']=='NOT_INSTALLED' and result['score'] is None


def test_judge_disabled_before_import():
    assert evaluators.evaluate('deepeval',{'available_tools':['search']})['status']=='MODEL_JUDGE_DISABLED'


def test_fixed_provider_no_model():
    assert '"model_calls": 0' in call_api('unused',{}, {'vars':{'tools_called':['search']}})['output']


def test_installed_deepeval_deterministic_native_without_network(monkeypatch):
    import pytest
    import socket
    if evaluators.status()['deepeval']['status']=='NOT_INSTALLED':pytest.skip('optional SDK absent')
    def denied(*args,**kwargs):raise AssertionError('network forbidden')
    monkeypatch.setattr(socket.socket,'connect',denied)
    for called,expected_score in [(['search'],1.0),(['write'],0.0)]:
        result=evaluators.evaluate('deepeval',{'tools_called':called,'expected_tools':['search']})
        assert result['status']=='MEASURED_NATIVE',result
        assert result['score']==expected_score
        assert result['model_calls']==0
