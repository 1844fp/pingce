"""Independent assertions' observations for P1 finance, procurement and risk."""
import hashlib
import io
import json
from xml.etree import ElementTree
from zipfile import ZipFile

from http_workbench import checked

CFO = '/api/v1/cfo'
PROCUREMENT = '/api/v1/finance-workbench/procurement'
DOCUMENTS = '/api/v1/finance-workbench/documents'
RATIOS = {
    'revenue': '100.00', 'net_profit': '20.00', 'equity_open': '60.00', 'equity_close': '100.00',
    'current_assets': '60.00', 'current_liabilities': '20.00', 'inventory_close': '10.00',
    'liabilities': '40.00', 'assets': '100.00', 'receivables_open': '10.00', 'receivables_close': '30.00',
    'cost': '30.00', 'credit_sales': '80.00', 'inventory_open': '20.00',
    'operating_cash_flow': '35.01', 'capex': '15.00', 'expense': '25.00',
}


def ratios(client, login, edge):
    values = {'revenue': '0.00', 'net_profit': '5.00'} if edge else RATIOS
    source = {'period': '2026-01', 'currency': 'CNY', 'source_reference': 'synthetic:approved-input',
              'version': 'fixture-v1', 'data_kind': 'simulated', 'values': values}
    malformed = checked(client.post(CFO + '/inputs', json={
        **source, 'values': {**values, 'revenue': '0.001'}}))
    submitted = checked(client.post(CFO + '/inputs', json=source))
    if submitted.status_code != 201:
        return {'submit': submitted.status_code}
    identifier = submitted.json()['id']
    base = CFO + '/inputs/' + identifier
    pending = checked(client.get(base + '/ratios'))
    login('reviewer-a')
    approved = checked(client.post(base + '/approve'))
    calculated = checked(client.get(base + '/ratios'))
    body = calculated.json()
    scenario = checked(client.post(base + '/scenario', json={
        'revenue_change': '-0.10', 'cost_change': '0.10', 'expense_change': '0'})).json()
    login('admin-b')
    foreign = checked(client.get(base + '/ratios'))
    return {'precision_rejected': malformed.status_code, 'pending': pending.status_code,
            'approved': approved.json().get('status'), 'foreign': foreign.status_code,
            'source_matches': body.get('source') == source and body.get('source_id') == identifier,
            'version': body.get('algorithm_version'), 'ratios': body.get('ratios'),
            'scenario': {key: scenario.get(key) for key in ('value', 'reason', 'operating_profit', 'adjusted')},
            'scenario_source_matches': scenario.get('source_id') == identifier}


def backtest(client, batch):
    payload = {'start_period': '2026-01', 'end_period': '2026-04', 'currency': 'CNY', 'window': 2}
    tested = checked(client.post(CFO + '/backtests', json=payload))
    missing = checked(client.post(CFO + '/backtests', json={**payload, 'end_period': '2026-05'}))
    body = tested.json()
    sources = body.get('sources') or []
    return {'status': tested.status_code, 'missing_month': missing.status_code,
            'sources': [[row.get('period'), row.get('revenue'), row.get('batch_ids') == [batch]]
                        for row in sources],
            **{key: body.get(key) for key in ('parameters', 'method', 'predictions', 'mae',
                                              'naive_mae', 'forecast_next')}}


def procurement(client, login, conflicting):
    fixture = {'case_id': 'synthetic-five', 'kind': 'contract', 'external_id': 'synthetic-document',
               'version': 'fixture-v1', 'date': '2026-01-03', 'currency': 'CNY', 'amount': '999999999999.99',
               'supplier': 'S01', 'quantity': '2.000001', 'source_reference': 'synthetic:five',
               'data_kind': 'simulated'}
    match_path = PROCUREMENT + '/synthetic-five/match'
    evidence_path = PROCUREMENT + '/evidence'
    login('reader-a')
    readonly = checked(client.post(evidence_path, json=fixture))
    login('admin-a')
    contract = checked(client.post(evidence_path, json=fixture))
    if contract.status_code != 201:
        return {'contract': contract.status_code}
    incomplete = checked(client.get(match_path)).json()
    duplicate = checked(client.post(evidence_path, json=fixture))
    overwrite = checked(client.post(evidence_path, json={**fixture, 'version': 'fixture-v2'}))
    hashes = {'contract': contract.json().get('sha256')}
    for kind in ('purchase_order', 'receipt', 'invoice', 'payment'):
        payload = {**fixture, 'kind': kind}
        if conflicting and kind == 'payment':
            payload.update(amount='999999999999.98', quantity='2.000002', supplier='S02')
        response = checked(client.post(evidence_path, json=payload))
        if response.status_code != 201:
            return {'registration': response.status_code, 'kind': kind}
        hashes[kind] = response.json().get('sha256')
    matched = checked(client.get(match_path)).json()
    observed = matched.get('evidence') or {}
    wrong_currency = checked(client.get(match_path, params={'currency': 'USD'}))
    login('admin-b')
    foreign = checked(client.get(match_path))
    return {'reader': readonly.status_code, 'incomplete': incomplete.get('status'),
            'missing': incomplete.get('missing'), 'duplicate': duplicate.json().get('status'),
            'overwrite': overwrite.status_code, 'status': matched.get('status'),
            'differences': [item.get('field') for item in matched.get('differences', [])],
            'version': matched.get('rule_version'), 'evidence_count': len(observed),
            'hashes_match': bool(observed) and {key: item.get('sha256') for key,item in observed.items()} == hashes
            and all(item.get('sha256') == hashlib.sha256(json.dumps(item['source'], sort_keys=True,
                    ensure_ascii=False, separators=(',', ':')).encode()).hexdigest() for item in observed.values()),
            'contract_exact': [observed.get('contract', {}).get('source', {}).get(key)
                               for key in ('amount', 'quantity', 'supplier')],
            'wrong_currency': wrong_currency.status_code, 'foreign': foreign.status_code}


def risk(client, login, positive):
    if positive:
        budget = checked(client.post('/api/v1/finance/registers', json={
            'external_id': 'synthetic-budget', 'kind': 'budget', 'period': '2026-06',
            'department': 'D02', 'amount': '40.00', 'data_kind': 'simulated'}))
        supplier = checked(client.post('/api/v1/finance-workbench/suppliers', json={
            'supplier': 'S01', 'registered_date': '2026-06-01',
            'source_reference': 'synthetic:registration', 'data_kind': 'simulated'}))
        if budget.status_code != 201 or supplier.status_code != 201:
            return {'budget': budget.status_code, 'supplier': supplier.status_code}
    document_ids = []
    for index, amount in enumerate(('6000.00', '6000.00', '10000.01') if positive else ('20.00',)):
        response = checked(client.post(DOCUMENTS, json={
            'external_id': f'synthetic-risk-{index}', 'kind': 'expense',
            'date': '2026-06-06' if positive else '2026-02-02', 'amount': amount,
            'employee': 'E01' if positive else '', 'invoice': 'I01' if positive else '',
            'supplier': 'S01' if positive else '', 'data_kind': 'simulated'}))
        if response.status_code != 201:
            return {'document': response.status_code}
        document_ids.append(response.json()['id'])
    period = '2026-06' if positive else '2026-02'
    params = {'start_period': period, 'end_period': period, 'currency': 'CNY'}
    result = checked(client.get('/api/v1/finance-workbench/risks', params=params)).json()
    login('admin-b')
    foreign = checked(client.get('/api/v1/finance-workbench/risks', params=params)).json()
    def linked(identifier):
        if identifier in document_ids:
            return f'document-{document_ids.index(identifier)}'
        return identifier
    return {'version': result.get('rule_version'),
            'rules': {rule['rule']: {'status': rule['status'], 'findings': sorted({
                linked(identifier) for item in rule['findings'] for identifier in item['evidence_ids']}),
                'classification_valid': all(item.get('classification') == 'risk_lead' for item in rule['findings'])}
                for rule in result.get('rules', [])},
            'foreign_all_unassessed': len(foreign.get('rules', [])) == 8 and all(
                rule['status']=='not_evaluated' and not rule['findings'] for rule in foreign['rules'])}


def exports(client, batch, evidence):
    from openpyxl import load_workbook
    from pypdf import PdfReader

    output = {}
    params = {'start_period': '2026-01', 'end_period': '2026-01', 'currency': 'CNY'}
    for file_format in ('xlsx', 'docx', 'pdf'):
        response = checked(client.get('/api/v1/exports/finance.' + file_format, params=params))
        if response.status_code != 200:
            output[file_format] = {'status': response.status_code}
            continue
        content = response.content
        evidence.append({'export': file_format, 'sha256': hashlib.sha256(content).hexdigest()})
        if file_format == 'xlsx':
            workbook = load_workbook(io.BytesIO(content), read_only=True)
            try:
                cells = list(workbook.active.values)
                row = dict(zip(cells[2], cells[3]))
                output[file_format] = {key: row.get(key) for key in (
                    'period','currency','revenue','cost','expense','gross_profit','operating_profit','data_kind')}
                output[file_format]['batch_matches'] = row.get('batch_ids') == batch
            finally:
                workbook.close()
        else:
            if file_format == 'docx':
                with ZipFile(io.BytesIO(content)) as archive:
                    xml = ElementTree.fromstring(archive.read('word/document.xml'))
                    text = '\n'.join(node.text or '' for node in xml.iter()
                                     if node.tag == '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t')
            else:
                text = '\n'.join(page.extract_text() or '' for page in PdfReader(io.BytesIO(content)).pages)
            compact = ''.join(text.split())
            output[file_format] = {'amount': '收入100.00' in compact or '收入：100.00' in compact,
                                   'operating_profit': '经营利润100.00' in compact or '经营利润：100.00' in compact,
                                   'batch_matches': batch in compact, 'simulated': 'simulated' in compact,
                                   'period_currency': '2026-01' in compact and 'CNY' in compact}
    return output


def aging(client, login):
    rows = [('current', '2026-04-01', 'CNY'), ('late', '2026-02-28', 'CNY'),
            ('older', '2025-12-31', 'CNY'), ('foreign-currency', '2026-02-28', 'USD')]
    for identifier, due, currency in rows:
        response = checked(client.post('/api/v1/finance/registers', json={
            'external_id': identifier, 'kind': 'receivable', 'period': '2026-01',
            'currency': currency, 'department': 'D01', 'counterparty': 'C01',
            'amount': '25.51', 'settled': '5.50', 'due_date': due, 'data_kind': 'simulated'}))
        if response.status_code != 201:
            return {'registration': response.status_code}
    params = {'as_of': '2026-03-31', 'currency': 'CNY', 'kind': 'receivable'}
    route = '/api/v1/finance/aging'
    result = checked(client.get(route, params=params)).json()
    login('reader-b')
    foreign = checked(client.get(route, params=params)).json()
    return {'outstanding': result.get('outstanding'), 'foreign_total': foreign.get('outstanding'),
            'rows': sorted([[row['external_id'], row['outstanding'], row['days_overdue'], row['aging_bucket']]
                            for row in result.get('rows', [])])}


def cashflow(client, batch):
    route = '/api/v1/bank/transactions'
    common = {'posting_date': '2026-01-03', 'reference': 'SIM-0',
              'category': 'operating', 'data_kind': 'simulated'}
    for payload in ({**common, 'external_id': 'match', 'inflow': '100.00'},
                    {**common, 'external_id': 'expense', 'reference': 'other', 'outflow': '9.99'},
                    {**common, 'external_id': 'usd', 'currency': 'USD', 'inflow': '50.00'}):
        response = checked(client.post(route, json=payload))
        if response.status_code != 201:
            return {'registration': response.status_code}
    params = {'start_period': '2026-01', 'end_period': '2026-01', 'currency': 'CNY'}
    reconcile = '/api/v1/bank/reconcile'
    exact = checked(client.get(reconcile, params=params)).json()
    flow = checked(client.get('/api/v1/finance/cashflow', params=params)).json()
    forecast = checked(client.get('/api/v1/finance/cashflow/forecast',
                                  params={'currency': 'CNY', 'history_end': '2026-03'})).json()
    duplicate = checked(client.post(route, json={**common, 'external_id': 'candidate', 'inflow': '100.00'}))
    ambiguous = checked(client.get(reconcile, params=params)).json()
    return {'matched': [[row['ledger']['net'], row['ledger']['batch_ids'] == [batch]]
                        for row in exact.get('matches', [])],
            'unmatched_bank': [row['external_id'] for row in exact.get('unmatched_bank', [])],
            'cashflow': [[row['category'], row['inflow'], row['outflow'], row['net'], row['data_kind']]
                         for row in flow.get('rows', [])],
            'missing_periods': forecast.get('missing_periods'), 'missing_forecast': forecast.get('rows'),
            'candidate_created': duplicate.status_code, 'after_duplicate_matches': len(ambiguous.get('matches', [])),
            'ambiguous_candidates': sorted([[len(row['bank']),len(row['ledger'])]
                                            for row in ambiguous.get('ambiguous', [])])}
