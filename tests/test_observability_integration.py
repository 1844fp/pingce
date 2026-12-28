from fastapi.testclient import TestClient
from apps.api.main import app
from apps.api.observability import sample_context

def test_status_is_not_connection_claim():
    result=TestClient(app).get('/api/v1/integrations/agent-stack')
    assert result.status_code==200
    assert result.json()['external_connections_verified'] is False
    assert result.json()['model_calls_authorized'] is True
    assert result.json()['provider_calls_enabled'] is False
    assert result.json()['budget_status']=='APPROVED'

def test_frozen_identity_and_unknown_usage():
    c=sample_context('session','trace',{'input':{'agent_id':'writer','parent_agent_id':'manager','usage':{'input_tokens':100}}})
    assert c['agent_name']=='writer' and c['parent_agent_id']=='manager'
    assert all(v is None for v in c['usage'].values())
    assert sample_context('s','t',{'input':'scalar'})['agent_name'] is None
