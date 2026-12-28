"""Fixed synthetic requests for the P0 read and import journeys."""
import csv
import hashlib
import io
import re
from zipfile import ZipFile, ZipInfo

THEMES = {
    'balances': ('account_code,opening_debit,opening_credit,closing_debit,closing_credit', '6001,0,1.20,0,2.40'),
    'statements': ('statement,item_code,amount', 'income,revenue,-1.20'),
    'receivables': ('counterparty,due_date,amount,settled', 'C01,2026-04-01,12.30,2.00'),
    'payables': ('counterparty,due_date,amount,settled', 'S01,2026-04-01,12.30,2.00'),
    'budget': ('department,amount', 'D01,12.30'),
    'invoices': ('invoice_number,supplier,amount', 'I01,S01,12.30'),
    'reimbursements': ('employee,department,invoice_number,amount', 'E01,D01,I01,12.30'),
    'bank': ('account,direction,amount,reference', 'B01,inflow,12.30,R01'),
}

EXPENSES = (
    ('2026-03-01', 'CNY', 'D01', '30.00'),
    ('2026-03-01', 'CNY', 'D02', '50.00'),
    ('2026-03-01', 'CNY', 'D03', '40.00'),
    ('2026-03-01', 'CNY', 'D04', '20.00'),
    ('2026-03-01', 'CNY', 'D05', '10.00'),
    ('2026-03-01', 'CNY', 'D06', '5.00'),
    ('2026-03-01', 'USD', 'D06', '99.00'),
    ('2026-04-01', 'CNY', 'D06', '99.00'),
    ('2025-03-01', 'CNY', 'D02', '25.00'),
)


def checked(response):
    if response.status_code >= 500 or response.is_redirect:
        raise RuntimeError('Unexpected server error or redirect')
    return response


def finance(client, operation, batch):
    if operation == 'department_expense':
        response = checked(client.get('/api/v1/finance/departments', params={
            'start_period': '2026-03', 'end_period': '2026-03',
            'currency': 'CNY', 'metric': 'expense', 'limit': 2}))
    else:
        question = '查询2026年3月费用最高的五个部门' if operation == 'finance_top5' else '执行任意SQL'
        response = checked(client.get('/api/v1/finance-query', params={'q': question, 'currency': 'CNY'}))
    body = response.json()
    if response.status_code != 200:
        return {'status': response.status_code, 'error_code': body.get('error', {}).get('code')}
    rows = body.get('rows')
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        return {'status': 200, 'invalid_rows': True}
    result = {'status': 200, 'metric': body.get('metric'), 'version': body.get('metric_version'),
              'scope': body.get('scope'), 'rows': [
                  {'department': row.get('department'), 'amount': row.get('amount'),
                   'source_ok': row.get('batch_ids') == [batch] and row.get('data_kind') == ['simulated']}
                  for row in rows]}
    if operation == 'department_expense':
        result.update(currency=body.get('currency'), period=[body.get('start_period'), body.get('end_period')],
                      prior=[[row.get('prior_amount'), row.get('yoy'), row.get('yoy_reason'),
                              row.get('prior_batch_ids') == [batch] if row.get('prior_amount') is not None
                              else row.get('prior_batch_ids') == []] for row in rows])
    else:
        result.update(mode=body.get('mode'), query=body.get('query'))
    return result


def source(theme, file_format, identifier):
    header, values = THEMES[theme]
    raw = f'external_id,date,currency,{header}\n{identifier},2026-03-01,CNY,{values}\n'.encode()
    if file_format == 'csv':
        return raw
    from openpyxl import Workbook
    workbook = Workbook()
    for row in csv.reader(io.StringIO(raw.decode())):
        workbook.active.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    workbook.close()
    # Freeze both document timestamps and ZIP entry timestamps.
    fixed = io.BytesIO()
    with ZipFile(buffer) as generated, ZipFile(fixed, 'w') as archive:
        for name in sorted(generated.namelist()):
            content = generated.read(name)
            if name == 'docProps/core.xml':
                content = re.sub(rb'(>)[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:]+Z(<)',
                                 rb'\g<1>2026-03-01T00:00:00Z\g<2>', content)
            archive.writestr(ZipInfo(name), content)
    return fixed.getvalue()


def preview(client, theme, file_format, identifier, evidence, quarantined=False):
    raw = source(theme, file_format, identifier)
    if quarantined:
        raw += b'invalid,2026-03-02,CNY,D01,12.345\n'
    digest = hashlib.sha256(raw).hexdigest()
    evidence.append({'theme': theme, 'format': file_format, 'sha256': digest})
    response = checked(client.post(f'/api/v1/theme-imports/{theme}/preview',
                                  files={'file': (f'fixture.{file_format}', raw)},
                                  data={'data_kind': 'simulated'}))
    return response, raw, digest


def import_theme(client, theme, evidence):
    result = {}
    for file_format in ('csv', 'xlsx'):
        response, raw, digest = preview(client, theme, file_format, file_format, evidence)
        if response.status_code != 201:
            result[file_format] = {'preview': response.status_code}
            continue
        data = response.json()
        snapshot = data['snapshot']
        base = '/api/v1/theme-imports/' + data['preview_id']
        downloaded = checked(client.get(base + '/source'))
        confirmed = checked(client.post(base + '/confirm', json={'expected_snapshot_hash': snapshot['snapshot_hash']}))
        row = snapshot['accepted'][0]['normalized'] if len(snapshot['accepted']) == 1 else {}
        result[file_format] = {
            'preview': response.status_code, 'confirm': confirmed.status_code,
            'confirmed_count': confirmed.json().get('accepted'),
            'accepted': len(snapshot['accepted']), 'quarantined': len(snapshot['quarantined']),
            'original_preserved': downloaded.status_code == 200 and downloaded.content == raw,
            'sha_matches': snapshot['source'].get('sha256') == digest,
            'format': snapshot['source'].get('format'), 'row': row,
        }
    return result


def import_controls(client, operation, organization, login, evidence):
    response, raw, digest = preview(client, 'budget', 'csv', 'controls', evidence,
                                    quarantined=operation == 'theme_quarantine')
    if response.status_code != 201:
        return {'preview': response.status_code}
    data = response.json()
    base = '/api/v1/theme-imports/' + data['preview_id']
    if operation == 'theme_quarantine':
        rejected = checked(client.post(base + '/confirm'))
        snapshot = data['snapshot']
        stale = checked(client.post(base + '/confirm', json={
            'acknowledge_quarantine': True, 'expected_snapshot_hash': '0' * 64}))
        approved = checked(client.post(base + '/confirm', json={
            'acknowledge_quarantine': True, 'expected_snapshot_hash': snapshot['snapshot_hash']}))
        return {'without_ack': rejected.status_code, 'stale_snapshot': stale.status_code,
                'with_ack': approved.status_code, 'accepted': approved.json().get('accepted'),
                'quarantined': approved.json().get('quarantined'),
                'isolated_rows': [row.get('source_row') for row in snapshot['quarantined']]}
    manifest = base + '/source-manifest'
    if operation == 'theme_manifest':
        missing = checked(client.get(manifest)).json().get('report', {}).get('status')
        controls = dict(version='source-control-v1', organization_id=organization, theme='budget',
                        source_sha256=digest, row_count=1, business_key_count=1,
                        currency_totals={'CNY': {'amount': '12.30'}})
        matched = checked(client.put(manifest, json=controls))
        bad, _, bad_digest = preview(client, 'budget', 'csv', 'mismatch', evidence)
        if bad.status_code != 201:
            return {'mismatch_preview': bad.status_code}
        bad_base = '/api/v1/theme-imports/' + bad.json()['preview_id']
        mismatch = checked(client.put(bad_base + '/source-manifest', json={
            **controls, 'source_sha256': bad_digest, 'row_count': 2}))
        overwrite = checked(client.put(manifest, json={**controls, 'row_count': 2}))
        confirmed = checked(client.post(base + '/confirm'))
        blocked = checked(client.post(bad_base + '/confirm'))
        login('reader-a')
        reader_put = checked(client.put(manifest, json=controls))
        login('admin-b')
        other_get = checked(client.get(manifest))
        return {'missing': missing, 'matched': matched.json().get('report', {}).get('status'),
                'mismatched': mismatch.json().get('report', {}).get('status'),
                'overwrite': overwrite.status_code, 'confirm': confirmed.status_code,
                'mismatch_confirm': blocked.status_code, 'reader_put': reader_put.status_code,
                'other_org_get': other_get.status_code}
    period = '/api/v1/enterprise/periods/2026-03/'
    closed = checked(client.post(period + 'close', json={'expected_version': 0, 'reason': 'synthetic lock'}))
    blocked = checked(client.post(base + '/confirm'))
    reopened = checked(client.post(period + 'reopen', json={'expected_version': 1, 'reason': 'synthetic reopen'}))
    confirmed = checked(client.post(base + '/confirm'))
    replay = checked(client.post(base + '/confirm'))
    revoked = checked(client.post(base + '/revoke', json={'reason': 'synthetic revoke'}))
    after_revoke = checked(client.post(base + '/confirm'))
    downloaded = checked(client.get(base + '/source'))
    return {'close': closed.json().get('status'), 'blocked': blocked.status_code,
            'reopen': reopened.json().get('status'), 'confirm': confirmed.json().get('status'),
            'repeat_same_batch': replay.status_code == 200 and replay.json().get('id') == data['preview_id']
            and 'accepted' not in replay.json(),
            'revoke': revoked.json().get('status'), 'reconfirm': after_revoke.status_code,
            'original_preserved': downloaded.status_code == 200 and downloaded.content == raw}
