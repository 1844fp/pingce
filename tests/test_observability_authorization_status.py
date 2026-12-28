from apps.api.observability import stack_status
from integrations.observability.gateway import gateway_status


def test_authorization_does_not_enable_unbudgeted_calls():
    state=stack_status()
    assert state['model_calls_authorized'] is True
    assert state['provider_calls_enabled'] is False
    assert state['budget_status']=='APPROVED'
    assert state['budget_limit']['amount']=='10.00'
    assert state['pricing_status']=='PENDING'
    assert state['external_connections_verified'] is False


def test_gateway_history_is_not_live_health():
    state=gateway_status()
    assert state['deployment_status']=='NOT_LIVE_PROBED'
    assert state['service_runtime_verified'] is False
    assert state['provider_calls_enabled'] is False
    assert state['historical_verification_report'].endswith('20261123.json')
