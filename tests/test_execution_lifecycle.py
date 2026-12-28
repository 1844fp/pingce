import json
import threading
import uuid
import pytest
from fastapi.testclient import TestClient
from apps.api.main import app
from apps.api import worker
from apps.api.worker_lock import exclusive_worker
from apps.api import main


@pytest.fixture
def isolated_queue(tmp_path, monkeypatch):
    monkeypatch.setattr(main,'DB',tmp_path/'queue.db')
    main.init()
    with TestClient(app) as client:
        dataset=client.post('/api/v1/datasets',json={'name':'调度用例','snapshot':'synthetic',
            'cases':[{'id':str(i),'input':i,'expected':i} for i in range(2)]}).json()
        target=client.post('/api/v1/targets',json={'name':'调度目标','adapter':'fixture','revision':'1'}).json()
        yield client, {'name':'调度实验','dataset_id':dataset['id'],'target_id':target['id']}


def test_overload_preserves_idempotent_lookup(monkeypatch, isolated_queue):
    from concurrent.futures import ThreadPoolExecutor
    monkeypatch.setenv('EVAL_MAX_PENDING_RUNS','1')
    client,plan=isolated_queue
    def submit(key):
        return client.post('/api/v1/runs',headers={'Idempotency-Key':key},json=plan)
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses=list(pool.map(submit,['one','two']))
    assert sorted(r.status_code for r in responses)==[201,503]
    admitted=next(i for i,r in enumerate(responses) if r.status_code==201)
    full=responses[1-admitted]
    assert full.json()['detail']['code']=='QUEUE_FULL' and full.headers['Retry-After']=='5'
    original=responses[admitted].json()['id']
    assert submit(['one','two'][admitted]).json()['id']==original
    assert worker.work_once()
    assert submit(['two','one'][admitted]).status_code==201


def test_stop_preserves_finished_sample_and_queued_run(monkeypatch, isolated_queue):
    client,plan=isolated_queue
    ids=[client.post('/api/v1/runs',headers={'Idempotency-Key':key},json=plan).json()['id']
         for key in ('running','queued')]
    stop=threading.Event()
    def execute(case,spec):
        assert case['id']=='0'
        assert not worker.work_once()
        stop.set()
        return {'output':case['expected']}
    monkeypatch.setattr(worker,'execute',execute)
    assert worker.work_once(stop)
    assert not worker.work_once(stop)
    worker.recover()
    interrupted,queued=[client.get(f'/api/v1/runs/{rid}').json() for rid in ids]
    assert interrupted['status']=='ERROR' and interrupted['summary']['gate']=='INCOMPLETE'
    assert len(interrupted['results'])==1 and queued['status']=='QUEUED'
    with main.connection() as db:
        assert db.execute("SELECT count(*) FROM audit_events WHERE action='run.interrupted'").fetchone()[0]==1


def test_child_worker_recovers_interrupted_run_and_exits_on_parent_eof(isolated_queue):
    import os
    import subprocess
    import sys
    client,plan=isolated_queue
    rid=client.post('/api/v1/runs',headers={'Idempotency-Key':'interrupted'},json=plan).json()['id']
    with main.connection() as db:
        db.execute("UPDATE runs SET status='RUNNING' WHERE id=?",(rid,))
    child=subprocess.run([sys.executable,'-m','apps.api.worker','--stop-on-parent-eof'],
                         input=b'',capture_output=True,timeout=15,env={**os.environ,'EVAL_DB':str(main.DB)})
    assert child.returncode==0, child.stderr.decode(errors='replace')
    result=client.get(f'/api/v1/runs/{rid}').json()
    assert result['status']=='ERROR' and result['results']==[]
    with main.connection() as db:
        metadata=db.execute("SELECT metadata FROM audit_events WHERE action='run.interrupted'").fetchone()[0]
        assert json.loads(metadata)['reason']=='startup_recovery'


def test_worker_guard_rejects_second_and_releases(tmp_path):
    path=tmp_path/'isolated.db'
    with exclusive_worker(path):
        with pytest.raises(RuntimeError,match='已有 Worker'):
            with exclusive_worker(path): pass
    with exclusive_worker(path): pass


def test_cancel_during_target_discards_late_result(monkeypatch):
    client=TestClient(app)
    ds=client.post('/api/v1/datasets',json={'name':'取消验收','snapshot':'synthetic','cases':[{'id':str(i),'input':i,'expected':i} for i in range(2)]}).json()
    target=client.post('/api/v1/targets',json={'name':'受控慢目标','adapter':'fixture','revision':'1'}).json()
    rid=client.post('/api/v1/runs',headers={'Idempotency-Key':str(uuid.uuid4())},json={'name':'运行中取消','dataset_id':ds['id'],'target_id':target['id']}).json()['id']
    entered=threading.Event(); release=threading.Event(); calls=[]
    def blocked(case,spec):
        calls.append(case['id']); entered.set()
        if not release.wait(5): raise TimeoutError('test release not received')
        return {'output':case['expected'],'actions':[]}
    monkeypatch.setattr(worker,'execute',blocked)
    thread=threading.Thread(target=worker.work_once)
    thread.start()
    try:
        assert entered.wait(5)
        assert client.post(f'/api/v1/runs/{rid}/cancel').json()['status']=='CANCELLED'
    finally: release.set(); thread.join(5)
    assert not thread.is_alive()
    result=client.get(f'/api/v1/runs/{rid}').json()
    assert result['status']=='CANCELLED' and result['summary']['gate']=='INCOMPLETE'
    assert result['results']==[] and len(calls)==1
