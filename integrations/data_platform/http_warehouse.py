"""DataHub approval and PostgreSQL publication observations."""
import hashlib
import json
import os
import secrets
from urllib.parse import urlsplit

from http_workbench import checked

DOCUMENTS = '/api/v1/finance-workbench/documents'


def create(client, external_id):
    response = checked(client.post(DOCUMENTS, json={
        'external_id': external_id, 'kind': 'invoice', 'date': '2026-01-03',
        'amount': '25.50', 'data_kind': 'simulated'}))
    return response.status_code, response.json()


def approval(client, login):
    status, document = create(client, 'synthetic-approval')
    if status != 201:
        return {'create': status}
    identifier = document['id']
    base = f'{DOCUMENTS}/{identifier}'
    body = {'decision': 'approved', 'reason': 'synthetic independent review'}
    premature = checked(client.post(base + '/voucher-draft'))
    self_review = checked(client.post(base + '/review', json=body))
    login('reader-a')
    reader_review = checked(client.post(base + '/review', json=body))
    login('admin-b')
    other_review = checked(client.post(base + '/review', json=body))
    login('reviewer-a')
    approved = checked(client.post(base + '/review', json=body))
    replay = checked(client.post(base + '/review', json=body))
    draft = checked(client.post(base + '/voucher-draft'))
    outcome = approved.json()
    draft_body = draft.json()
    review = json.loads(outcome.get('review') or '{}')
    return {'create': status, 'premature_draft': premature.status_code,
            'self_review': self_review.status_code, 'reader_review': reader_review.status_code,
            'other_org_review': other_review.status_code, 'approve': approved.status_code,
            'review_actor_distinct': bool(review.get('reviewer')) and review.get('reviewer') != document['maker'],
            'snapshot_unchanged': outcome.get('snapshot_hash') == document['snapshot_hash'],
            'review_replay': replay.status_code, 'draft': draft_body.get('status'),
            'draft_source_matches': draft_body.get('source_id') == identifier,
            'currency': draft_body.get('currency'), 'data_kind': draft_body.get('data_kind'),
            'lines': draft_body.get('lines')}


def setup(directory, org_a, org_b, evidence):
    import psycopg
    from psycopg import sql

    dsn = os.environ['FINAGENT_WAREHOUSE_URL']
    port = urlsplit(dsn).port
    readers = {}
    with psycopg.connect(dsn) as db:
        platform = directory / 'data_platform'
        for path in [*sorted((platform / 'migrations').glob('*.sql')), platform / 'production_identity.sql']:
            raw = path.read_bytes()
            db.execute(raw.decode('utf-8-sig'))
            evidence.append({'migration': path.name, 'sha256': hashlib.sha256(raw).hexdigest()})
        evidence.append({'postgres_version': db.execute('SHOW server_version').fetchone()[0]})
        for name, org in [('eval_reader_a', org_a), ('eval_reader_b', org_b)]:
            secret = secrets.token_hex(24)
            db.execute(sql.SQL('CREATE ROLE {} LOGIN PASSWORD {} IN ROLE finagent_reader').format(
                sql.Identifier(name), sql.Literal(secret)))
            db.execute('INSERT INTO identity.login_organization VALUES (%s,%s)', (name, org))
            readers[org] = f'postgresql://{name}:{secret}@127.0.0.1:{port}/postgres'
    os.environ['FINAGENT_WAREHOUSE_PRODUCTION'] = '1'
    os.environ['FINAGENT_WAREHOUSE_READERS_JSON'] = json.dumps(readers)
    return dsn, readers


def publication(client, login, batch, org_a, connections, evidence):
    import psycopg

    dsn, readers = connections
    ledger_path = '/api/v1/warehouse/publish/' + batch
    published = checked(client.post(ledger_path))
    replay = checked(client.post(ledger_path))
    states = [published.json().get('status'), replay.json().get('status')]
    originals = {}
    results = {}
    for decision in ('approved', 'rejected'):
        login('admin-a')
        status, document = create(client, 'synthetic-' + decision)
        if status != 201:
            return {'document_create': status}
        identifier = document['id']
        raw = document['payload'].encode()
        digest = hashlib.sha256(raw).hexdigest()
        originals[identifier] = (raw, digest, decision)
        evidence.append({'document': decision, 'sha256': digest})
        base = f'{DOCUMENTS}/{identifier}'
        login('reviewer-a')
        reviewed = checked(client.post(base + '/review', json={'decision': decision, 'reason': 'synthetic review'}))
        first = checked(client.post(base + '/publish', json={'batch_id': batch}))
        second = checked(client.post(base + '/publish', json={'batch_id': batch}))
        results[decision] = {'review': reviewed.json().get('status'),
                             'publish_statuses': [first.status_code, second.status_code],
                             'receipt_matches': all(r.json().get('source_sha256') == digest and
                                                    r.json().get('organization_id') == org_a and
                                                    r.json().get('document_id') == identifier
                                                    for r in (first, second))}

    params = {'start_period': '2026-01', 'end_period': '2026-01', 'currency': 'CNY'}
    login('reader-a')
    mine = checked(client.get('/api/v1/warehouse/metrics', params=params))
    scoped = [{'revenue': row.get('revenue'), 'batch_matches': row.get('batch_ids') == [batch],
               'data_kind': row.get('data_kind')} for row in mine.json()] if mine.status_code == 200 else None
    login('admin-b')
    foreign_ledger = checked(client.post(ledger_path))
    foreign_document = checked(client.post(base + '/publish', json={'batch_id': batch}))
    other = checked(client.get('/api/v1/warehouse/metrics', params=params))
    own_status, own = create(client, 'synthetic-other')
    foreign_batch = checked(client.post(f"{DOCUMENTS}/{own['id']}/publish", json={'batch_id': batch})) if own_status == 201 else None

    with psycopg.connect(dsn) as db:
        counts = {}
        for table in ('metadata.data_batch', 'ods.raw_vouchers', 'dwd.fact_journal_entry', 'metadata.rejected_rows'):
            counts[table] = db.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
        rows = db.execute('SELECT document_id,original_content,source_sha256,original_payload,'
                          'validation_status,quality_errors FROM ods.workbench_evidence WHERE organization_id=%s AND batch_id=%s',
                          (org_a, batch)).fetchall()
        verified = {}
        for identifier, raw, digest, payload, state, errors in rows:
            expected_raw, expected_hash, decision = originals[identifier]
            verified[decision] = {'bytes_match': bytes(raw) == expected_raw and digest == expected_hash,
                                  'amount': payload.get('amount'), 'data_kind': payload.get('data_kind'),
                                  'state': state, 'errors': errors}
    with psycopg.connect(readers[org_a], autocommit=True) as db:
        try:
            db.execute('SELECT count(*) FROM ods.workbench_evidence')
        except psycopg.errors.InsufficientPrivilege:
            restricted = True
        else:
            restricted = False
    return {'ledger_states': states, 'ledger_batch_matches': all(r.json().get('batch_id') == batch for r in (published,replay)),
            'counts': counts, 'workbench': results, 'stored': verified, 'stored_rows': len(rows),
            'own_metrics': scoped, 'other_metrics': other.json() if other.status_code == 200 else None,
            'reader_base_table_denied': restricted, 'foreign_ledger': foreign_ledger.status_code,
            'foreign_document': foreign_document.status_code,
            'foreign_batch': foreign_batch.status_code if foreign_batch is not None else None}
