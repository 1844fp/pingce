"""Read explicitly mapped v1 spans from a consistent inbox snapshot."""
import hashlib
import json
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Annotated

from pydantic import AwareDatetime, Field
from apps.api.paper_metrics import Contract, Name, Snapshot

INBOX = Path(__file__).resolve().parents[2] / 'instances/writing/monitoring-events.db'
SpanId = Annotated[str, Field(pattern='^[0-9a-f]{32}$')]


class Binding(Contract):
    task_id: Name
    trace_id: SpanId
    span_id: SpanId


class ImportRequest(Contract):
    as_of: AwareDatetime
    bindings: list[Binding] = Field(min_length=1, max_length=5000)


class AutoImportRequest(Contract):
    as_of: AwareDatetime


def automatic_snapshot(manifest, cutoff, path):
    if not manifest.session_id:
        raise ValueError('freeze producer session_id before automatic reconciliation')
    tasks = {task.task_id:task for task in manifest.tasks}
    mode = 'business' if manifest.evidence_mode == 'real' else 'controlled_offline'
    evidence, admissions, terminal, latest, owners, starts = [], {}, {}, {}, {}, {}
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True)) as db:
        for raw, sha in db.execute('SELECT body,sha FROM events'):
            event = json.loads(raw)
            task_id = event.get('task_id')
            if task_id not in tasks or datetime.fromisoformat(event['occurred_at']) > cutoff:
                continue
            if (event.get('session_id'),event['source_revision'],event['evidence_mode']) != (manifest.session_id,manifest.version,mode):
                raise ValueError('producer task scope conflict')
            if hashlib.sha256(raw.encode()).hexdigest() != sha or event['schema_version'] != 1:
                raise ValueError('invalid producer evidence')
            evidence.append(dict(task_id=task_id,event_id=event['event_id'],sha256=sha))
            op = event['operation']
            key = event['trace_id'], event['span_id']
            if owners.setdefault(key,task_id) != task_id:
                raise ValueError('span belongs to multiple tasks')
            if op == 'task_admit' and event['event_type']=='completed':
                details = event['admission']
                task = tasks[task_id]
                expected = task.producer_stage or task.stage, task.producer_role or task.agent
                if task_id in admissions or (details['stage'],details['role']) != expected:
                    raise ValueError('conflicting task admission')
                admissions[task_id] = datetime.fromisoformat(event['occurred_at'])
            elif op in ('task_acceptance','task_stopped') and event['event_type']=='completed':
                if task_id in terminal:
                    raise ValueError('multiple task outcomes')
                value = event.get('acceptance') or event.get('stop_reason')
                terminal[task_id] = ('failed' if value == 'execution_failed' else value,
                                     datetime.fromisoformat(event['occurred_at']))
            elif event['span_kind'] in ('tool','model','retrieval'):
                if event['event_type']=='started':
                    starts[key]=event['occurred_at']
                if key not in latest or latest[key]['sequence'] < event['sequence']:
                    latest[key]=event
    attempts = {}
    for key, event in sorted(latest.items()):
        attempts.setdefault(event['task_id'],[]).append(attempt_from_event(key,event,starts.get(key)))
    receipts=[]
    for task_id in sorted({e['task_id'] for e in evidence}):
        if task_id not in admissions:
            raise ValueError('task evidence without completed admission')
        status, end = terminal.get(task_id, ('running', None))
        duration = None
        if end is not None:
            delta = end - admissions[task_id]
            if delta.total_seconds() < 0:
                raise ValueError('task terminal event precedes admission')
            duration = delta.days*86400000 + delta.seconds*1000 + delta.microseconds//1000
        receipts.append(dict(task_id=task_id,status=status,task_duration_ms=duration,attempts=attempts.get(task_id,[])))
    return Snapshot(as_of=cutoff,receipts=receipts),sorted(evidence,key=lambda e:e['event_id'])


def attempt_from_event(key, event, started_at=None):
    usage = event.get('usage') or {}
    model = event['span_kind'] == 'model'
    attempt = dict(attempt_id='/'.join(key), kind='model' if model else 'tool', name=event['operation'],
                   returned={'completed':True,'failed':False}.get(event['event_type']),
                   success=False if event['event_type']=='failed' else None)
    if model:
        attempt.update(input_tokens=usage.get('input'), output_tokens=usage.get('output'))
    if started_at and event['event_type'] in ('completed','failed'):
        duration = datetime.fromisoformat(event['occurred_at']) - datetime.fromisoformat(started_at)
        if duration.total_seconds() < 0:
            raise ValueError('negative attempt duration')
        attempt['elapsed_ms'] = duration.days*86400000 + duration.seconds*1000 + duration.microseconds//1000
    return attempt


def read_attempts(request, version, mode, db_path):
    mapping = {(b.trace_id, b.span_id): b.task_id for b in request.bindings}
    if len(mapping) != len(request.bindings):
        raise ValueError('span assigned more than once')
    latest, starts = {}, {}
    evidence = []
    uri = db_path.resolve().as_uri() + '?mode=ro'
    with closing(sqlite3.connect(uri, uri=True)) as db:
        for raw, digest in db.execute('SELECT body,sha FROM events'):
            event = json.loads(raw)
            key = event['trace_id'], event['span_id']
            if key not in mapping or datetime.fromisoformat(event['occurred_at']) > request.as_of:
                continue
            if hashlib.sha256(raw.encode()).hexdigest() != digest:
                raise ValueError('receipt digest mismatch')
            if event['source_revision'] != version or event['evidence_mode'] != mode:
                raise ValueError('manifest evidence scope mismatch')
            if event.get('task_id') is not None and event['task_id'] != mapping[key]:
                raise ValueError('task binding differs from producer receipt')
            if event['schema_version'] != 1 or event['span_kind'] not in ('model','tool','retrieval'):
                raise ValueError('expected v1 model, retrieval or tool span')
            evidence.append({'task_id':mapping[key], 'event_id':event['event_id'], 'sha256':digest})
            if event['event_type']=='started':
                starts[key]=event['occurred_at']
            if key not in latest or event['sequence'] > latest[key]['sequence']:
                latest[key] = event
    if latest.keys() != mapping.keys():
        raise ValueError('mapped span missing at cutoff')
    tasks = {}
    for key, event in sorted(latest.items()):
        tasks.setdefault(mapping[key], []).append(attempt_from_event(key,event,starts.get(key)))
    snapshot = Snapshot(as_of=request.as_of, receipts=[
        dict(task_id=task, status='unverified', attempts=calls) for task,calls in sorted(tasks.items())])
    return snapshot, sorted(evidence, key=lambda row:row['event_id'])
