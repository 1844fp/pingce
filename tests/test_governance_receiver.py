import hashlib
import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from apps.api.writing_event_receiver import create_app


def event(**fields):
    return dict(
        schema_version=1, site='writing', event_type='completed', span_kind='model',
        operation='call_model', source_revision='test', evidence_mode='controlled_offline',
        occurred_at='2026-12-15T00:00:00Z', sequence=2, event_id='1'*32,
        run_id='2'*32, trace_id='2'*32, span_id='3'*32,
    ) | fields


@pytest.fixture
def receiver(tmp_path):
    db = tmp_path / 'isolated.sqlite'
    with TestClient(create_app(db, 'fixture-token')) as client:
        def send(*events):
            return client.post('/v1/events', json={'events': events},
                               headers={'Authorization': 'Bearer fixture-token'})

        yield send, db


@pytest.mark.parametrize('terminal', ['completed', 'failed'])
def test_governance_persists_and_replays(receiver, terminal):
    send, db = receiver
    started = event(event_type='started', event_id='0'*32, sequence=1)
    detail = {'call_sha256': 'a'*64}
    if terminal == 'failed':
        detail.update(policy_version='v1.2-beta', duration_ms=0)
    ended = event(event_type=terminal, governance=detail)
    assert send(started, ended).json()['accepted'] == 2
    assert send(started, ended).json()['duplicates'] == 2
    assert send(ended | {'governance': detail | {'call_sha256': 'b'*64}}).status_code == 409
    with sqlite3.connect(db) as con:
        body = con.execute('SELECT body FROM events WHERE event_id=?', (ended['event_id'],)).fetchone()[0]
    assert json.loads(body)['governance'] == detail


def test_old_stored_digest_replays_without_governance(receiver):
    send, db = receiver
    old_event = event()
    old_body = old_event | dict.fromkeys((
        'agent_name', 'scope', 'task', 'stage', 'parent_span_id', 'session_id', 'usage', 'error_code',
    ))
    raw = json.dumps(old_body, sort_keys=True, separators=(',', ':'))
    digest = hashlib.sha256(raw.encode()).hexdigest()
    with sqlite3.connect(db) as con:
        con.execute('CREATE TABLE events(event_id TEXT PRIMARY KEY, body TEXT NOT NULL, '
                    'sha TEXT NOT NULL, export_status TEXT NOT NULL DEFAULT "PENDING")')
        con.execute('INSERT INTO events(event_id,body,sha) VALUES(?,?,?)', (old_event['event_id'], raw, digest))
    assert send(old_event).json()['duplicates'] == 1
    assert send(old_event | {'governance': {'call_sha256': 'a'*64}}).status_code == 409
    with sqlite3.connect(db) as con:
        assert con.execute('SELECT body,sha FROM events').fetchone() == (raw, digest)


@pytest.mark.parametrize('overrides', [
    {'event_type': 'started'},
    {'span_kind': 'tool'},
    {'operation': 'crossref_search'},
    {'governance': None},
    {'governance': {}},
    {'governance': {'call_sha256': 'A'*64}},
    {'governance': {'call_sha256': 'a'*63}},
    {'governance': {'call_sha256': 'a'*64, 'project_id': 'raw-id'}},
    {'governance': {'call_sha256': 'a'*64, 'policy_version': '中文'}},
    {'governance': {'call_sha256': 'a'*64, 'policy_version': 'v'*81}},
    {'governance': {'call_sha256': 'a'*64, 'duration_ms': -1}},
    {'governance': {'call_sha256': 'a'*64, 'duration_ms': True}},
    {'governance': {'call_sha256': 'a'*64, 'duration_ms': '1'}},
    {'governance': {'call_sha256': 'a'*64, 'duration_ms': None}},
])
def test_rejects_invalid_governance(receiver, overrides):
    send, db = receiver
    invalid = event(governance={'call_sha256': 'a'*64}) | overrides
    assert send(invalid).status_code == 422
    assert not db.exists()
