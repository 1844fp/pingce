"""Internal runner. Only fixed loopback operations and synthetic users."""
import hashlib
import json
import os
from pathlib import Path
import secrets
import socket
import sys
import threading
import time

SEED = (
    ('2026-01-03', 'CNY', '100.00'),
    ('2026-01-03', 'USD', '7.00'),
    ('2026-02-03', 'CNY', '25.00'),
)
FINANCE = '/api/v1/metrics/finance'


def seed(core, identity, organization, include_expenses, include_rejected, include_history, risk_dates,
         expense_history=False):
    rows = []
    history = (('2026-03-03', 'CNY', '60.00'), ('2026-04-03', 'CNY', '80.00')) if include_history else ()
    for index, (date, currency, amount) in enumerate(SEED + history):
        common = dict(posting_date=date, voucher_no=f'SIM-{index}', currency=currency,
                      department_code='D01')
        rows.extend((dict(common, line_no=1, account_code='1002', debit=amount, credit='0'),
                     dict(common, line_no=2, account_code='6001', debit='0', credit=amount)))
    if include_expenses:
        from http_workbench import EXPENSES
        for index, (date, currency, department, amount) in enumerate(EXPENSES):
            if risk_dates and date[5:7] == '03':
                date = date[:5] + '06' + date[7:]
            common = dict(posting_date=date, voucher_no=f'EXP-{index}', currency=currency,
                          department_code=department)
            rows.extend((dict(common, line_no=1, account_code='6602', debit=amount, credit='0'),
                         dict(common, line_no=2, account_code='1002', debit='0', credit=amount)))
    if expense_history:
        for month, amount in enumerate(('0.10','0.20','0.30','1000.00'),1):
            common = dict(posting_date=f'2026-{month:02d}-03', voucher_no=f'HIST-{month}',
                          currency='CNY', department_code='D01')
            rows.extend((dict(common,line_no=1,account_code='6602',debit=amount,credit='0'),
                         dict(common,line_no=2,account_code='1002',debit='0',credit=amount)))
    if include_rejected:
        rows.append(dict(posting_date='2026-01-03', voucher_no='SIM-UNBALANCED', currency='CNY',
                         department_code='D01', line_no=1, account_code='6001', debit='0', credit='5.00'))
    digest = hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()
    batch = core.ingest(identity.tenant_engine(organization), rows, digest, 'synthetic-evaluation',
                        kind='simulated', trusted_bootstrap=True)
    if batch['accepted_rows'] != len(rows) - int(include_rejected):
        raise RuntimeError('Synthetic seed rejected')
    return batch['batch_id'], digest


def observe(client, operation, batch):
    queries = {
        'cny_january': ('2026-01', 'CNY'),
        'usd_january': ('2026-01', 'USD'),
        'cny_february': ('2026-02', 'CNY'),
        'empty_period': ('2026-03', 'CNY'),
        'invalid_period': ('2026-13', 'CNY'),
        'other_org_finance': ('2026-01', 'CNY'),
    }
    if operation in queries:
        period, currency = queries[operation]
        response = client.get(FINANCE, params={'start_period': period, 'end_period': period,
                                              'currency': currency})
    elif operation == 'other_org_batch':
        response = client.get('/api/v1/imports/' + batch)
    elif operation == 'reader_write':
        response = client.post('/api/v1/reports', json={})
    elif operation == 'invalid_session':
        response = client.get(FINANCE, headers={'Authorization': 'Bearer invalid-synthetic-session'})
    elif operation == 'anonymous':
        response = client.get(FINANCE)
    else:
        raise ValueError('Unknown fixed scenario')
    if response.status_code >= 500 or response.is_redirect:
        raise RuntimeError('Unexpected server error or redirect')
    body = response.json()
    if response.status_code == 200 and isinstance(body, list) and operation in queries:
        # Compare the actual batch references before normalizing the generated identifier.
        body = [dict(row, batch_ids=['synthetic-seed'] if row.get('batch_ids') == [batch]
                     else row.get('batch_ids')) if isinstance(row, dict) else row for row in body]
    elif isinstance(body, dict) and isinstance(body.get('error'), dict):
        body = {'error_code': body['error'].get('code')}
    return {'status': response.status_code, 'body': body}


def run(directory, dependencies, operation):
    import httpx
    import uvicorn

    if os.environ.get('FINAGENT_AUTH_MODE') != 'users':
        raise RuntimeError('Isolated users mode is required')
    sys.path[:0] = [str(directory / 'backend'), str(directory)]
    sys.path.append(dependencies)
    sys.path.append(str(Path(dependencies).with_name('ci-clean-runtime')))
    if operation == 'hybrid_retrieval':
        sys.path.append(str(Path(dependencies).with_name('semantic-runtime')))
    if operation == 'briefing_supervisor':
        sys.path.append(str(Path(dependencies).with_name('export-runtime')))
    import app as core
    import identity

    core.app.state.db = core.engine('sqlite:///' + (directory / 'control.db').as_posix())
    core.app.state.tenant_root = directory / 'tenants'
    org_a = identity.create_org('Synthetic A')['id']
    org_b = identity.create_org('Synthetic B')['id']
    from http_workbench import THEMES, finance, import_controls, import_theme
    from http_warehouse import approval, publication, setup
    from http_finance_quality import ratios, backtest, procurement, risk, exports, aging, cashflow
    from http_evidence import annual, retrieval, seed_reports, long_reports, word_capture
    from http_orchestration import agent_approval, harness_faults, mcp_chain, leased_recovery, briefing, process_recovery
    from http_finance_followup import budget, expense, cashflow_backtest
    from http_supervision import supervise
    finance_operations = {'department_expense', 'finance_top5', 'finance_query_rejected'}
    import_operations = {'theme_manifest', 'theme_period_revoke', 'theme_quarantine'}
    theme = operation.removeprefix('theme_') if operation.startswith('theme_') else None
    is_warehouse = operation == 'warehouse_publish'
    is_approval = operation == 'workbench_approval'
    quality_operations = {'cfo_ratios', 'cfo_ratio_edges', 'revenue_backtest', 'procurement_match',
                          'procurement_conflict', 'risk_positive', 'risk_missing', 'aging', 'cashflow'}
    runtime_operations = {'agent_approval', 'mcp_chain', 'leased_recovery', 'briefing', 'process_recovery',
                          'briefing_supervisor'}
    followup_operations = {'budget_special', 'expense_backtest', 'cashflow_backtest'}
    needs_admin = (theme in THEMES or operation in import_operations or is_warehouse or is_approval
                   or operation in quality_operations or operation in runtime_operations
                   or operation in followup_operations or operation == 'hybrid_retrieval')
    if operation in ('long_reports','word_layout_capture'):
        batches, digest = seed_reports(core, identity, org_a)
    else:
        batch, digest = seed(core, identity, org_a, operation in finance_operations or operation in ('risk_positive','budget_special'),
                             is_warehouse or operation == 'mcp_chain', operation == 'revenue_backtest',
                             operation == 'risk_positive', operation == 'expense_backtest')
    password = secrets.token_urlsafe(24)
    identity.create_user('reader-a', password, org_a, 'reader')
    identity.create_user('reader-b', password, org_b, 'reader')
    if needs_admin:
        identity.create_user('admin-a', password, org_a, 'org_admin')
        identity.create_user('admin-b', password, org_b, 'org_admin')
    evidence = []
    if is_approval or is_warehouse or operation in ('cfo_ratios', 'cfo_ratio_edges', 'agent_approval','cashflow_backtest'):
        identity.create_user('reviewer-a', password, org_a, 'org_admin')
    if is_warehouse:
        connections = setup(directory, org_a, org_b, evidence)
    http_events = []
    if operation == 'mcp_chain':
        @core.app.middleware('http')
        async def observe_bearer(request, call_next):
            response = await call_next(request)
            if request.headers.get('authorization', '').startswith('Bearer '):
                http_events.append({'method': request.method, 'path': request.url.path,
                                    'status': response.status_code})
            return response
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(core.app, lifespan='off', log_level='error',
                                               access_log=False, ws='none'))
        thread = threading.Thread(target=server.run, kwargs={'sockets': [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 5
            while not server.started and thread.is_alive() and time.monotonic() < deadline:
                time.sleep(.01)
            if not server.started:
                raise RuntimeError('Loopback service did not start')
            with httpx.Client(base_url=f'http://127.0.0.1:{port}', trust_env=False,
                              follow_redirects=False, timeout=5) as client:
                role = 'anonymous'
                def login(username):
                    client.cookies.clear()
                    response = client.post('/api/v1/auth/login', json={'username': username, 'password': password})
                    session = client.cookies.get('finagent_session')
                    if response.status_code != 200 or not session:
                        raise RuntimeError('Synthetic identity setup failed')
                    return session
                if operation not in ('anonymous', 'invalid_session'):
                    role = 'admin-a' if needs_admin else 'reader-b' if operation.startswith('other_org_') else 'reader-a'
                    login(role)
                if operation in finance_operations:
                    output = finance(client, operation, batch)
                elif operation in import_operations:
                    output = import_controls(client, operation, org_a, login, evidence)
                elif theme in THEMES:
                    output = import_theme(client, theme, evidence)
                elif is_approval:
                    output = approval(client, login)
                elif is_warehouse:
                    output = publication(client, login, batch, org_a, connections, evidence)
                elif operation in ('cfo_ratios', 'cfo_ratio_edges'):
                    output = ratios(client, login, operation == 'cfo_ratio_edges')
                elif operation == 'revenue_backtest':
                    output = backtest(client, batch)
                elif operation in ('procurement_match', 'procurement_conflict'):
                    output = procurement(client, login, operation == 'procurement_conflict')
                elif operation in ('risk_positive', 'risk_missing'):
                    output = risk(client, login, operation == 'risk_positive')
                elif operation == 'report_exports':
                    output = exports(client, batch, evidence)
                elif operation == 'aging':
                    output = aging(client, login)
                elif operation == 'cashflow':
                    output = cashflow(client, batch)
                elif operation == 'annual_disclosure':
                    output = annual(client, directory, evidence)
                elif operation == 'hybrid_retrieval':
                    output = retrieval(client, login, evidence)
                elif operation == 'long_reports':
                    output = long_reports(client, batches, evidence)
                elif operation == 'word_layout_capture':
                    output = word_capture(client,batches)
                elif operation == 'agent_approval':
                    output = agent_approval(client, login, batch, evidence)
                elif operation == 'harness_faults':
                    output = harness_faults(directory)
                elif operation == 'mcp_chain':
                    output = mcp_chain(client, login, batch, directory, dependencies, evidence, http_events)
                elif operation == 'leased_recovery':
                    output = leased_recovery(client, login, core, identity, org_a, directory)
                elif operation == 'briefing':
                    output = briefing(client, login, batch)
                elif operation == 'budget_special':
                    output = budget(client, login, batch)
                elif operation == 'expense_backtest':
                    output = expense(client, login, batch)
                elif operation == 'cashflow_backtest':
                    output = cashflow_backtest(client, login)
                elif operation == 'process_recovery':
                    output = process_recovery(client, identity, org_a, directory, batch, evidence)
                elif operation == 'briefing_supervisor':
                    output = supervise(client, core, identity, org_a, directory, evidence)
                else:
                    output = observe(client, operation, batch)
        finally:
            server.should_exit = True
            thread.join(5)
            for engine in identity.engines.values():
                engine.dispose()
            core.app.state.db.dispose()
    return {'output': output, 'actions': ['native_http'], 'trace': [
        {'name': operation, 'transport': 'loopback TCP', 'role': role,
         'snapshot_sha256': digest, 'observed_status': output.get('status'), 'source_files': evidence}],
        'usage': {'modelCalls': 0}}


if __name__ == '__main__':
    request = json.load(sys.stdin)
    if not isinstance(request, dict) or set(request) != {'operation'}:
        raise ValueError('Only fixed operations are supported')
    print(json.dumps(run(Path(sys.argv[1]), sys.argv[2], request['operation'])))
