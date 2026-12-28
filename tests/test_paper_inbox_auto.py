import hashlib
import json
import sqlite3
import pytest
from apps.api.paper_inbox import automatic_snapshot
from apps.api.paper_metrics import Manifest, reconcile
from datetime import datetime, timezone


@pytest.mark.parametrize(('operation','detail','status'),[
    ('task_acceptance',{'acceptance':'saved_needs_review'},'saved_needs_review'),
    ('task_stopped',{'stop_reason':'disconnected'},'disconnected'),
    ('task_stopped',{'stop_reason':'execution_failed'},'failed'),
    ('task_stopped',{'stop_reason':'cancelled'},'cancelled')])
def test_auto_scope_and_terminal(tmp_path,operation,detail,status):
    now=datetime(2026,11,27,tzinfo=timezone.utc)
    path=tmp_path/'inbox.db'
    task='1'*32
    session='2'*32
    manifest=Manifest(run_id='paper',session_id=session,version='v1',evidence_mode='synthetic',
                      tasks=[dict(task_id=task,stage='draft',agent='writer',due_at=now)])
    events=[('task_admit','workflow',{'admission':{'stage':'draft','role':'writer'}}),
            ('call_model','model',{'usage':{'input':9,'output':2}}),(operation,'workflow',detail)]
    with sqlite3.connect(path) as db:
        db.execute('create table events(body text, sha text)')
        for seq,(op,kind,fields) in enumerate(events):
            raw=json.dumps(dict(schema_version=1,task_id=task,trace_id='3'*32,session_id=session,
                event_id=f'{seq:032x}',span_id=f'{seq:032x}',event_type='completed',source_revision='v1',
                occurred_at=now.isoformat(),evidence_mode='controlled_offline',span_kind=kind,
                sequence=seq+1,operation=op,**fields))
            db.execute('insert into events values(?,?)',(raw,hashlib.sha256(raw.encode()).hexdigest()))
            if kind=='model':
                started=json.loads(raw)
                started.update(event_type='started',event_id='a'*32,sequence=1,usage=None,
                               occurred_at='2026-11-26T23:59:59.750000+00:00')
                start_raw=json.dumps(started)
                db.execute('insert into events values(?,?)',(start_raw,hashlib.sha256(start_raw.encode()).hexdigest()))
    snapshot,sources=automatic_snapshot(manifest,now,path)
    row=reconcile(manifest,snapshot)['stages'][0]
    assert len(sources)==4 and row['task_statuses']=={status:1} and row['on_time']==0
    assert snapshot.receipts[0].attempts[0].elapsed_ms==250
    assert row['model_usage']['input_tokens']['known_sum']==9
    earlier=now.replace(day=26)
    assert not automatic_snapshot(manifest,earlier,path)[1]
    for changes in ({'session_id':'4'*32},{'version':'v2'},{'evidence_mode':'real'}):
        with pytest.raises(ValueError,match='scope conflict'):
            automatic_snapshot(manifest.model_copy(update=changes),now,path)
