"""Independent receiver contracts, distinct from real session/job evidence."""
import pytest
import os,json,hashlib,sqlite3,zipfile
from pathlib import Path
from xml.etree import ElementTree
from fastapi.testclient import TestClient
from apps.api.writing_event_receiver import create_app

def row(**changes):
    return dict(schema_version=1,site='writing',event_type='started',span_kind='workflow',agent_name=None,operation='perform_stage',source_revision='audit',evidence_mode='controlled_offline',occurred_at='2026-11-25T00:00:00Z',sequence=1,event_id='1'*32,run_id='2'*32,trace_id='2'*32,span_id='3'*32)|changes

@pytest.fixture
def post(tmp_path):
    client=TestClient(create_app(tmp_path/'sessions.db','test-only'))
    return lambda value:client.post('/v1/events',json={'events':[value]},headers={'Authorization':'Bearer test-only'})

def test_legacy_missing_session_is_idempotent_with_null(post):
    assert post(row()).json()['accepted']==1
    assert post(row(session_id=None)).json()['duplicates']==1

def test_session_is_immutable_for_same_span(post):
    assert post(row(session_id='a'*32)).status_code==200
    assert post(row(session_id='b'*32,event_id='4'*32,sequence=2,event_type='completed')).status_code==409
    assert post(row(session_id=None,event_id='5'*32,sequence=2,event_type='completed')).status_code==409
    assert post(row(session_id='a'*32,event_id='6'*32,sequence=2,event_type='completed')).status_code==200

@pytest.mark.parametrize('first,second',[(None,'a'*32),('a'*32,None),('a'*32,'b'*32)])
def test_trace_session_cannot_drift_between_spans(post,first,second):
    assert post(row(session_id=first)).status_code==200
    assert post(row(session_id=second,event_id='4'*32,span_id='5'*32)).status_code==409

@pytest.mark.parametrize('session',['a'*32,'b'*32])
def test_new_trace_can_share_session_or_use_another(post,session):
    assert post(row(session_id='a'*32)).status_code==200
    assert post(row(session_id=session,event_id='4'*32,span_id='5'*32,trace_id='6'*32,run_id='6'*32)).status_code==200

@pytest.mark.parametrize('value',['','a'*31,'a'*33,'A'*32,'project-title',123,{},[]])
def test_invalid_session_rejected(post,value):
    assert post(row(session_id=value)).status_code==422

@pytest.mark.parametrize('operation',['job_execute','job_artifact','job_timeout_unknown','job_recover_unknown'])
def test_job_operation_contract(post,operation):
    assert post(row(operation=operation,session_id='a'*32)).status_code==200

@pytest.mark.parametrize('operation,terminal,expected',[
    ('job_timeout_unknown','completed','UNKNOWN'),
    ('job_recover_unknown','completed','UNKNOWN'),
    ('job_execute','failed','FAILED'),
    ('job_execute',None,'INCOMPLETE'),
])
def test_console_never_promotes_unknown_or_incomplete_to_success(tmp_path,operation,terminal,expected):
    from scripts.sync_langfuse_console import inbox_summary
    path=tmp_path/'states.db'
    client=TestClient(create_app(path,'audit'))
    events=[row(operation=operation)]
    if terminal:events.append(row(operation=operation,event_type=terminal,sequence=2,event_id='4'*32))
    assert client.post('/v1/events',json={'events':events},headers={'Authorization':'Bearer audit'}).status_code==200
    result=inbox_summary(path)
    assert result['status']=='OK'
    assert result['spans'][0]['state']==expected

@pytest.mark.skipif(os.environ.get('EVAL_SESSION_EVIDENCE')!='1',reason='Explicit read-only real artifact evidence audit')
def test_real_pptx_and_sessions_recorded_evidence():
    root=Path(__file__).resolve().parents[1]
    folder=root/'work/writing-session-jobs-7126b5eaba2141b29d66956b9084f27c'
    report=json.loads((folder/'sessions-jobs-receiver-readback.json').read_text(encoding='utf8'))
    artifact=report['artifact'];file=Path(artifact['file']);data=file.read_bytes()
    assert len(data)==artifact['bytes']==15104
    assert hashlib.sha256(data).hexdigest()==artifact['sha256']
    with zipfile.ZipFile(file) as archive:
        assert archive.testzip() is None
        for part in artifact['verified_parts']:ElementTree.fromstring(archive.read(part))
    ledger_files=list((file.parent/'real/.agent-jobs').glob('*.json'))
    assert len(ledger_files)==1
    ledger=json.loads(ledger_files[0].read_text())
    assert ledger['status']=='completed' and ledger['digest']==artifact['sha256']
    assert ledger_files[0].with_suffix('.artifact').read_bytes()==data
    for name,status in [('unknown','timeout_unknown'),('interrupted','interrupted_unknown')]:
        records=file.parent/name/'.agent-jobs'
        assert not list(records.glob('*.artifact'))
        assert all(json.loads(p.read_text())['status']==status for p in records.glob('*.json'))
    rows=[]
    with sqlite3.connect((root/'instances/writing/monitoring-events.db').as_uri()+'?mode=ro',uri=True) as db:
        for batch in report['batches']:
            found=db.execute("SELECT body,sha FROM events WHERE json_extract(body,'$.run_id')=?",(batch['run_id'],)).fetchall()
            assert len(found)==batch['events']
            for body,sha in found:
                assert hashlib.sha256(body.encode()).hexdigest()==sha
                rows.append(json.loads(body))
    assert len(rows)==92
    assert len({r['session_id'] for r in rows if r['session_id']})==3
    assert any(r['session_id'] is None for r in rows)
    for tid in {r['trace_id'] for r in rows}:
        assert len({r['session_id'] for r in rows if r['trace_id']==tid})==1
