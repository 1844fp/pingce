from fastapi.testclient import TestClient
from apps.api.main import app


def test_stage_denominator_attempts_unknown_and_isolation():
    client = TestClient(app)
    url = '/api/v1/writing-metrics'
    instant = '2026-11-27T12:00:00Z'
    tasks = [dict(task_id=str(i), stage='review', agent='reviewer', due_at=instant) for i in range(10)]
    frozen = client.post(url+'/manifests', json=dict(run_id='paper', version='v1', evidence_mode='synthetic', tasks=tasks))
    assert frozen.status_code == 201, frozen.text
    rid = frozen.json()['id']
    calls = [dict(attempt_id='t', kind='tool', name='search', success=True, correct=False),
             dict(attempt_id='m', kind='model', name='reviewer', input_tokens=0)]
    receipts = [dict(task_id=str(i), status='completed', accepted_at=instant, evidence_ref='proof') for i in range(8)]
    receipts[0]['attempts'] = calls + calls
    receipts.append(dict(task_id='8', status='timeout'))
    payload = dict(as_of=instant, receipts=receipts)
    result = client.post(f'{url}/manifests/{rid}/snapshots', json=payload)
    assert result.status_code == 201, result.text
    report = result.json()
    row = report['body']['summary']['stages'][0]
    assert (row['completion_rate'], row['due_without_receipt']) == (.8, 1)
    assert row['tools']['search']['success']['rate'] == 1
    assert row['tools']['search']['correct']['rate'] == 0
    assert row['model_usage']['input_tokens']['known_sum'] == 0
    assert row['model_usage']['output_tokens']['known_sum'] is None
    link = f"{url}/snapshots/{report['id']}"
    assert client.get(link).json()['body'] == report['body']
    assert client.get(link, headers={'X-Project':'other'}).status_code == 404
    receipts[0]['attempts'].append(dict(calls[0], success=False))
    assert client.post(f'{url}/manifests/{rid}/snapshots', json=payload).status_code == 422


def test_worker_review_and_late_acceptance_preserve_original_snapshot():
    import uuid
    from datetime import datetime, timedelta, timezone
    from apps.api.worker import work_once

    client = TestClient(app)
    cases = client.get('/api/v1/templates/yanxu-writing').json()
    dataset = client.post('/api/v1/datasets', json=cases).json()
    target = client.post('/api/v1/targets', json={
        'name':'本地模块', 'adapter':'yanxu-local', 'revision':'offline-v1', 'mode':'correct'
    }).json()
    run = client.post('/api/v1/runs', json={
        'name':'工作队列至任务对账', 'dataset_id':dataset['id'], 'target_id':target['id']
    }, headers={'Idempotency-Key':str(uuid.uuid4())}).json()
    deadline = datetime.now(timezone.utc)
    tasks = [dict(task_id=case['id'], stage='local_evaluation', agent='worker',
                  due_at=deadline.isoformat()) for case in dataset['body']['cases']]
    url = '/api/v1/writing-metrics'
    manifest = client.post(url+'/manifests', json=dict(run_id=run['id'], version='offline-v1',
                            evidence_mode='synthetic', tasks=tasks)).json()
    endpoint = f"{url}/manifests/{manifest['id']}/snapshots"
    assert work_once()
    results = client.get('/api/v1/runs/'+run['id']).json()['results']
    receipts = [dict(task_id=r['case_id'], status='completed') for r in results]
    before = client.post(endpoint, json=dict(as_of=deadline.isoformat(), receipts=[])).json()
    first = results[0]
    reviewed = client.post(f"/api/v1/runs/{run['id']}/reviews", json={
        'case_id':first['case_id'], 'repetition':0, 'decision':'PASS', 'reason':'隔离集成测试复核'
    })
    assert reviewed.status_code == 201, reviewed.text
    accepted = datetime.now(timezone.utc)
    receipts[0].update(accepted_at=accepted.isoformat(), evidence_ref=first['trace_id'])
    after = client.post(endpoint, json=dict(as_of=(accepted+timedelta(seconds=1)).isoformat(), receipts=receipts)).json()
    row = after['body']['summary']['stages'][0]
    assert row['due_without_receipt'] == row['on_time'] == 0
    assert row['task_statuses'] == {'completed':len(tasks)}
    assert before['body']['summary']['stages'][0]['due_without_receipt'] == len(tasks)
    assert client.get(f"{url}/snapshots/{before['id']}").json()['body'] == before['body']


def test_mapped_inbox_rejects_double_assignment_and_preserves_unknown(tmp_path, monkeypatch):
    from apps.api import paper_inbox
    from apps.api.writing_event_receiver import create_app
    client = TestClient(app)
    inbox = tmp_path/'inbox.db'
    monkeypatch.setattr(paper_inbox, 'INBOX', inbox)
    receiver = TestClient(create_app(inbox, 'local-test'))
    trace, span = '1'*32, '2'*32
    instant = '2026-11-26T00:00:00Z'
    event = dict(schema_version=1, site='writing', event_type='completed', span_kind='tool',
                 operation='citation_status', source_revision='offline-v1', evidence_mode='controlled_offline',
                 occurred_at=instant, sequence=2, event_id='3'*32, run_id=trace, trace_id=trace, span_id=span)
    assert receiver.post('/v1/events', json={'events':[event]}, headers={'Authorization':'Bearer local-test'}).status_code == 200
    tasks = [dict(task_id=i, stage='citation', agent='worker', due_at=instant) for i in ('one','two')]
    frozen = client.post('/api/v1/writing-metrics/manifests',json=dict(run_id='local',
                         version='offline-v1', evidence_mode='synthetic', tasks=tasks)).json()
    route = f"/api/v1/writing-metrics/manifests/{frozen['id']}/inbox"
    binding = dict(task_id='one', trace_id=trace, span_id=span)
    response = client.post(route,json=dict(as_of=instant,bindings=[binding]))
    assert response.status_code == 201, response.text
    report = response.json()['body']
    assert report['source_events'][0]['event_id'] == event['event_id']
    row = report['summary']['stages'][0]
    assert row['on_time'] == 0 and row['task_statuses']['unverified'] == 1
    stats = row['tools']['citation_status']
    assert stats['returned']['rate'] == 1 and stats['success']['rate'] is None
    assert client.post(route,json=dict(as_of=instant,bindings=[binding,dict(binding,task_id='two')])).status_code == 422
