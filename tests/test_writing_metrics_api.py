from fastapi.testclient import TestClient
from apps.api import main

def test_diagnostic_persistent_project_and_site_isolation(monkeypatch):
    c=TestClient(main.app)
    response=c.post('/api/v1/writing-metrics/diagnostic')
    assert response.status_code==201,response.text
    result=response.json();rid=result['id']
    assert result['body']['evidence_mode']=='synthetic'
    assert result['body']['real_quality_validated'] is False
    assert c.get('/api/v1/writing-metrics/reports/'+rid).json()['body']==result['body']
    assert any(r['id']==rid for r in c.get('/api/v1/writing-metrics/reports').json())
    assert c.get('/api/v1/writing-metrics/reports/'+rid,headers={'X-Project':'other'}).status_code==404
    assert c.post('/api/v1/writing-metrics/reports',json={'document':{}}).status_code==422
    monkeypatch.setattr(main,'profile',lambda:'data')
    assert c.get('/api/v1/writing-metrics/reports').status_code==404
    assert c.post('/api/v1/writing-metrics/diagnostic').status_code==404
