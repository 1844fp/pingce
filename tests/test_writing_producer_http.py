"""Real loopback HTTP transport and SQLite inbox; the model response is simulated."""
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import sqlite3
import subprocess
import threading
import time

import pytest
import uvicorn

from apps.api.writing_event_receiver import create_app


DRIVER = """
const originalFetch = globalThis.fetch;
globalThis.fetch = (url, options) => {
  if (url !== 'http://127.0.0.1:8769/v1/events') throw Error('unexpected destination');
  return originalFetch(process.env.TEST_ENDPOINT, options);
};
const m = await import(process.argv[1]);
const session = () => m.withWritingSession('a'.repeat(48), async () => {
  await m.withWritingTask('first-private-id', async () => {
    await m.writingTaskEvent('task_admit', {admission:{stage:'draft', role:'writing', task:'draft',
      expected_artifact:'stage_output', scope:'section', due_at:null, budget_version:null}}, async()=>{});
    const plan=m.writingCoordinates('draft',['ch1','ch2'],[{heading:'ch1'},{heading:'ch2'}],['V1']);
    await m.observeWritingPlan(plan);
    await m.monitorWritingStage(async () => {
      m.recordWritingAssignment({agent:'writing',stage:'draft',action:'draft'});
      await m.withWritingStep(plan,0,1,'V1','write',()=>m.writingSpan('model','call_model', async () =>
        m.recordWritingUsage({usage:{prompt_tokens:15, completion_tokens:7}},'fake','fake-model','private-request-id')));
    });
    await m.writingTaskEvent('task_acceptance', {acceptance:'saved_needs_review'},async()=>{});
  });
  await m.withWritingTask('second-private-id', () =>
    m.writingTaskEvent('task_stopped',{stop_reason:'cancelled'}, async()=>{}));
});
await session();
"""


def test_business_producer_to_local_http_inbox(tmp_path, monkeypatch):
    from apps.api import main, paper_inbox
    from fastapi.testclient import TestClient
    from datetime import datetime, timezone
    producer = Path(os.environ.get('WRITING_SITE_ROOT', 'E:/AI/codex/writing-site')) / 'src/writing-monitor.mjs'
    if not producer.is_file() or not shutil.which('node'):
        pytest.skip('local writing-site and Node are required for this integration')
    db = tmp_path / 'inbox.db'
    monkeypatch.setattr(paper_inbox, 'INBOX', db)
    api = TestClient(main.app)
    def producer_key(kind, raw):
        return hashlib.sha256(f'yanxu-writing-{kind}-v1\0{raw}'.encode()).hexdigest()[:32]
    due = datetime.now(timezone.utc).isoformat()
    manifest = api.post('/api/v1/writing-metrics/manifests',json={
        'run_id':'two-chapter-probe','version':'http-test','evidence_mode':'synthetic',
        'session_id':producer_key('session','a'*48),
        'tasks':[dict(task_id=producer_key('task', job), stage='draft', agent='writing', due_at=due)
                 for job in ('first-private-id','missing-chapter')]
    })
    assert manifest.status_code == 201, manifest.text
    chapters = [dict(chapter_key=hashlib.sha256(json.dumps(['yanxu-writing-chapter-v1','draft',name],
                     separators=(',',':')).encode()).hexdigest()[:32], chapter_index=i, parts=1)
                for i,name in enumerate(('ch1','ch2'),1)]
    planned = api.post('/api/v1/writing-metrics/prospective-chapters',json={
        'run_id':'two-chapter-probe','session_id':producer_key('session','a'*48),'version':'http-test',
        'stage':'draft','producer_role':'writing','evidence_mode':'synthetic','budget_cny_fen':0,
        'due_at':due,'rounds':['V1'],'chapters':chapters})
    assert planned.status_code == 201, planned.text
    token = secrets.token_hex(24)
    server = uvicorn.Server(uvicorn.Config(create_app(db, token), log_level='error', lifespan='off'))
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        port = listener.getsockname()[1]
        thread = threading.Thread(target=server.run, kwargs={'sockets':[listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started and time.monotonic() < deadline:
                time.sleep(0.02)
            assert server.started
            env = {k:v for k,v in os.environ.items() if not k.startswith('YANXU_WRITING_MONITOR')}
            env.update(YANXU_WRITING_MONITOR_TASKS='1', YANXU_WRITING_MONITOR_TOKEN=token,
                       YANXU_WRITING_MONITOR_MODE='controlled_offline', YANXU_WRITING_MONITOR_REVISION='http-test',
                       TEST_ENDPOINT=f'http://127.0.0.1:{port}/v1/events')
            proc = subprocess.run(['node','--input-type=module','-e',DRIVER,producer.resolve().as_uri()],
                                  capture_output=True, text=True, env=env, timeout=15)
            assert proc.returncode == 0 and 'delivery_failed' not in proc.stderr, proc.stderr
        finally:
            server.should_exit = True
            thread.join(timeout=5)
    with sqlite3.connect(db) as connection:
        rows = [json.loads(raw) for raw, in connection.execute('select body from events')]
    assert len(rows) == 14
    assert all(r['evidence_mode'] == 'controlled_offline' for r in rows)
    assert 'private-' not in json.dumps(rows)
    assert len({r['session_id'] for r in rows}) == 1
    finished = {r['operation']:r for r in rows if r['event_type'] == 'completed'}
    model = finished['call_model']
    assert model['parent_span_id'] == finished['perform_stage']['span_id']
    assert model['task_id'] == finished['task_admit']['task_id'] == finished['task_acceptance']['task_id']
    assert finished['task_admit']['admission']['scope'] == 'section'
    assert finished['task_acceptance']['acceptance'] == 'saved_needs_review'
    assert finished['task_stopped']['task_id'] != model['task_id']
    assert finished['task_stopped']['stop_reason'] == 'cancelled'
    assert (model['usage']['input'],model['usage']['output'],model['usage']['total']) == (15,7,None)
    assert model['metering']['request_id_sha256'] == hashlib.sha256(b'private-request-id').hexdigest()
    rid = manifest.json()['id']
    snap = api.post(f'/api/v1/writing-metrics/manifests/{rid}/inbox',
                    json={'as_of':datetime.now(timezone.utc).isoformat()})
    assert snap.status_code == 201, snap.text
    row = snap.json()['body']['summary']['stages'][0]
    assert (row['due'], row['on_time'], row['due_without_receipt']) == (2, 0, 1)
    assert row['task_statuses']['saved_needs_review'] == 1
    assert row['model_usage']['latency']['observed'] == 1
    assert row['task_latency']['observed'] == row['task_latency']['missing'] == 1
    report_url = f"/api/v1/writing-metrics/snapshots/{snap.json()['id']}/report.txt"
    report = api.get(report_url)
    assert '输入 Token 已知小计 15' in report.text and '输出 Token 已知小计 7' in report.text
    assert 'private-id' not in report.text
    assert api.get(report_url,headers={'X-Project':'other'}).status_code == 404
    url = "/api/v1/writing-metrics/prospective-chapters/" + planned.json()['id'] + "/chapter-grid"
    resolved = api.post(url,json={'as_of':datetime.now(timezone.utc).isoformat()})
    assert resolved.status_code == 201, resolved.text
    grid = resolved.json()['body']
    assert (grid['planned_coordinates'],grid['observed_coordinates'],grid['accepted_coordinates']) == (2,1,None)
