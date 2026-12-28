"""Independent protocol contract; controlled events do not prove business coverage."""
import sqlite3
import json
import pytest
import hashlib
import os
from pathlib import Path
from fastapi.testclient import TestClient
from apps.api.writing_event_receiver import create_app

TOOLS=('project_context','knowledge_search_project','evidence_batch','citation_status','quality_status','data_profile','empirical_validate','artifact_status','job_submit','job_status')

@pytest.mark.skipif(os.environ.get('EVAL_LIFECYCLE_EVIDENCE')!='1',reason='Explicit recorded evidence audit')
def test_final_tool_success_failure_records_preserve_sources():
    root=Path(__file__).resolve().parents[1]
    report=json.loads((root/'work/writing-monitor-final-2192f1dcfb9e4b208078b18ed9eecdff/lifecycle-http-result.json').read_text())
    rows=[]
    with sqlite3.connect((root/'instances/writing/monitoring-events.db').as_uri()+'?mode=ro',uri=True) as db:
        for batch in report['batches']:
            stored=db.execute("SELECT body,sha FROM events WHERE json_extract(body,'$.run_id')=?",(batch['run_id'],)).fetchall()
            assert len(stored)==batch['events']
            for body,sha in stored:
                assert hashlib.sha256(body.encode()).hexdigest()==sha
                row=json.loads(body)
                assert row['evidence_mode']=='controlled_offline' and row['source_revision']
                rows.append(row)
    assert len(report['batches'])==23 and len(rows)==74
    for op in set(TOOLS)-{'citation_status'}:
        assert any(r['operation']==op and r['event_type']=='completed' for r in rows)
        failed=[r for r in rows if r['operation']==op and r['event_type']=='failed']
        assert failed and all(r['error_code']=='operation_failed' for r in failed)

def event(operation,kind='tool'):
    return dict(schema_version=1,site='writing',event_type='started',span_kind=kind,agent_name=None,operation=operation,source_revision='audit-frozen-source',evidence_mode='controlled_offline',occurred_at='2026-11-25T00:00:00Z',sequence=1,event_id='1'*32,run_id='2'*32,trace_id='2'*32,span_id='3'*32)

@pytest.mark.parametrize('operation',TOOLS+('resume_stage','cancel_request','cancel_confirmed'))
def test_documented_operations_are_accepted_without_inventing_terminal(tmp_path,operation):
    path=tmp_path/'audit.db'
    client=TestClient(create_app(path,'audit'))
    row=event(operation,'tool' if operation in TOOLS else 'workflow')
    response=client.post('/v1/events',json={'events':[row]},headers={'Authorization':'Bearer audit'})
    assert response.status_code==200,response.text
    with sqlite3.connect(path) as db:
        saved=db.execute('SELECT body,sha,export_status FROM events').fetchall()
    assert len(saved)==1
    assert json.loads(saved[0][0])['event_type']=='started'
    assert json.loads(saved[0][0])['source_revision']=='audit-frozen-source'
    assert len(saved[0][1])==64
    assert saved[0][2]=='PENDING'


@pytest.mark.skipif(os.environ.get('EVAL_LIFECYCLE_EVIDENCE')!='1',reason='Explicit read-only recorded business evidence audit')
def test_actual_lifecycle_inbox_matches_receipts_and_hashes():
    root=Path(__file__).resolve().parents[1]
    report=json.loads((root/'work/writing-lifecycle-9a48de0b065449b19699174f95d8d251/lifecycle-http-result.json').read_text())
    events=[]
    with sqlite3.connect((root/'instances/writing/monitoring-events.db').as_uri()+'?mode=ro',uri=True) as db:
        for batch in report['batches']:
            rows=db.execute("SELECT body,sha FROM events WHERE json_extract(body,'$.run_id')=?",(batch['run_id'],)).fetchall()
            assert len(rows)==batch['events']
            for raw,digest in rows:
                assert hashlib.sha256(raw.encode()).hexdigest()==digest
                row=json.loads(raw)
                assert row['source_revision']=='controlled-tools-lifecycle'
                assert row['evidence_mode']=='controlled_offline'
                events.append(row)
    assert len(events)==36
    readback=json.loads((root/'reports/lifecycle-live-readback-20261125.json').read_text())
    assert {r['trace_id'] for r in readback['traces']}=={r['run_id'] for r in report['batches']}
    assert sum(r['observations'] for r in readback['traces'])==18
    for trace in readback['traces']:
        local=[e for e in events if e['trace_id']==trace['trace_id']]
        assert trace['events']==len(local)
        assert trace['observations']==len({e['span_id'] for e in local})
        assert set(trace['operations'])=={e['operation'] for e in local}
        assert trace['parent_and_operation_verified'] is True
    terminal=lambda op:[e for e in events if e['operation']==op and e['event_type']=='completed']
    request=terminal('cancel_request');confirmed=terminal('cancel_confirmed');resume=terminal('resume_stage')
    assert len(request)==len(confirmed)==len(resume)==1
    assert request[0]['trace_id']!=confirmed[0]['trace_id']
    assert request[0]['occurred_at']<=confirmed[0]['occurred_at']<=resume[0]['occurred_at']
    assert any(e['operation']=='perform_stage' and e['event_type']=='failed' for e in events)
    for row in terminal('project_context'):
        parents=[e for e in events if e['trace_id']==row['trace_id'] and e['span_id']==row['parent_span_id']]
        assert parents and all(e['operation'] in ('workflow_tools_before','workflow_tools_after') for e in parents)
