import concurrent.futures
import uuid

import pytest
from fastapi.testclient import TestClient
from apps.api import agentops, agentops_queue as queue, main


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv('EVAL_SERVICE_PROFILE', 'hub')
    monkeypatch.setattr(main, 'DB', str(tmp_path / 'queue.db'))
    main.init()


def submit(project='w', priority=1):
    return queue.enqueue(project, str(uuid.uuid4()), priority, 120)['request_id']


def test_atomic_claim_project_quota_and_priority():
    submit('w', 0)
    first = submit('w', 2)
    submit('w', 9)
    other = submit('other', 0)
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        leases = [r for r in pool.map(lambda i: queue.claim(), range(8)) if r]
    ids = {r['request_id'] for r in leases}
    assert len(leases) == len(ids) == 3
    assert first in ids and other in ids
    assert queue.claim() is None


def test_expired_lease_fenced_and_bounded(monkeypatch):
    now = [100.]
    monkeypatch.setattr(queue, 'clock', lambda: now[0])
    job = submit()
    old = queue.claim()
    now[0] += queue.LEASE - 1
    assert queue.heartbeat(old)
    now[0] += 2
    assert queue.claim() is None
    now[0] += queue.LEASE
    new = queue.claim()
    assert new['attempt'] == 2
    assert not queue.heartbeat(old)
    assert not queue.finish(old, {'status':'ERROR'})
    now[0] += queue.LEASE
    assert queue.claim() is None
    assert queue.get('w', job)['error'] == 'LEASE_EXHAUSTED'


def test_running_cancel_fences_and_budget_expires(monkeypatch):
    job = submit()
    lease = queue.claim()
    assert not queue.cancel('other', job)
    assert queue.cancel('w', job)
    assert not queue.heartbeat(lease)
    assert not queue.finish(lease, {'status':'ERROR'})
    assert queue.claim() is None
    assert queue.get('w', job)['status'] == 'CANCELLED'
    next_job = submit()
    lease = queue.claim()
    monkeypatch.setattr(queue, 'clock', lambda: lease['deadline'] + 1)
    assert not queue.finish(lease, {'status':'NEEDS_REVIEW'})
    assert queue.get('w', next_job)['error'] == 'BUDGET_EXCEEDED'


def test_input_drift(monkeypatch):
    job = submit()
    monkeypatch.setattr(queue, 'revision', lambda: 'changed')
    monkeypatch.setattr(agentops, 'run', lambda *_: pytest.fail('unexpected run'))
    assert queue.work_once()
    assert queue.get('w', job)['error'] == 'VERSION_CHANGED'


def test_api_scope_quota_and_idempotency(monkeypatch):
    c = TestClient(main.app)
    url = '/api/v1/agentops/jobs'
    req = {'request_id': str(uuid.uuid4()), 'priority': 2}
    path = url + '/' + req['request_id']
    assert c.post(url, json=req).status_code == 202
    assert c.post(url, json=req).status_code == 202
    assert c.post(url, json=dict(req, priority=3)).status_code == 409
    assert c.post(url, json=dict(req, model='gpt')).status_code == 422
    assert c.get(path, headers={'X-Project':'other'}).status_code == 404
    assert c.post(path + '/cancel', headers={'X-Project':'other'}).status_code == 404
    assert len(c.get(url).json()) == 1
    monkeypatch.setattr(queue, 'PENDING_LIMIT', 1)
    assert c.post(url, json={}).status_code == 429
    assert c.post(path + '/cancel').json()['status'] == 'CANCELLED'
    assert queue.claim() is None
    monkeypatch.setattr(main, 'profile', lambda: 'data')
    assert c.get(url).status_code == 404
    assert c.post(url, json={}).status_code == 404


def test_real_offline_replay():
    c = TestClient(main.app)
    url = '/api/v1/agentops/jobs'
    job = c.post(url, json={}).json()
    assert queue.work_once()
    row = c.get(url + '/' + job['request_id']).json()
    assert row['status'] == 'NEEDS_REVIEW', row
    report, = c.get('/api/v1/agentops/reports').json()
    assert row['report_id'] == report['id']
    assert report['body']['model_calls'] == 0 and report['body']['release_approved'] is False
    assert report['body']['comparison']['candidate'] == 5
    assert not queue.work_once()


def test_two_independent_worker_processes():
    import os
    import subprocess
    import sys

    ids = [submit() for _ in range(2)]
    env = dict(os.environ, EVAL_DB=main.DB, EVAL_SERVICE_PROFILE='hub')
    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(subprocess.run, [sys.executable, '-B', '-m', 'apps.api.agentops_queue', '--once'],
                               env=env, timeout=120, check=True) for _ in ids]
        for future in futures:
            future.result()
    rows = [queue.get('w', rid) for rid in ids]
    assert all(r['status'] == 'NEEDS_REVIEW' and r['attempt'] == 1 for r in rows), rows
    assert len({r['report_id'] for r in rows}) == 2


def test_cancel_seen_at_stage_boundary(monkeypatch):
    job = submit()

    def cancel_and_observe(event):
        assert not event.is_set()
        queue.cancel('w', job)
        assert event.is_set()
        return {'status':'CANCELLED'}

    monkeypatch.setattr(agentops, 'run', cancel_and_observe)
    assert queue.work_once()
    assert queue.get('w', job)['status'] == 'CANCELLED'
    assert not queue.get('w', job)['report_id']
