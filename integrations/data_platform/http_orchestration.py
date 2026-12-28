"""P2 observations from the real HTTP, LangGraph, MCP and lease implementations."""
import asyncio
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import site
import subprocess
import sys
import threading
import time

from http_workbench import checked

QUERY = {'start_period': '2026-01', 'end_period': '2026-01', 'currency': 'CNY'}
RUNS = '/api/v1/agent-runs'
SPECIALISTS = {'analysis', 'audit', 'budget'}


def agent_approval(client, login, batch, evidence):
    started = time.monotonic()
    response = checked(client.post(RUNS, json=QUERY, timeout=15))
    first_ms = round((time.monotonic() - started) * 1000)
    if response.status_code != 201:
        return {'create': response.status_code}
    initial = response.json()
    base = RUNS + '/' + initial['task_id']
    decision = {'decision': 'approved', 'reason': 'synthetic independent review'}
    self_review = checked(client.post(base + '/review', json=decision))
    preapproval = checked(client.post(base + '/resume')).json()
    login('admin-b')
    foreign_resume = checked(client.post(base + '/resume'))
    foreign_read = checked(client.get(base))
    login('reviewer-a')
    approved = checked(client.post(base + '/review', json=decision))
    repeated_review = checked(client.post(base + '/review', json=decision))
    started = time.monotonic()
    completed = checked(client.post(base + '/resume', timeout=15)).json()
    resumed_ms = round((time.monotonic() - started) * 1000)
    persisted = checked(client.get(base)).json().get('result')
    replay = checked(client.post(base + '/resume')).json()
    values = completed.get('results', {})
    initial_trace = initial.get('trace', [])
    completed_trace = completed.get('trace', [])
    evidence.append({'initial_ms': first_ms, 'resume_ms': resumed_ms,
                     'initial_node_events': initial_trace, 'resume_node_events': completed_trace})
    login('admin-a')
    another = checked(client.post(RUNS, json={**QUERY, 'intent': 'budget'}))
    if another.status_code != 201:
        return {'reject_case_create': another.status_code}
    rejected_base = RUNS + '/' + another.json()['task_id']
    login('reviewer-a')
    rejected = checked(client.post(rejected_base + '/review', json={**decision, 'decision': 'rejected'}))
    denied = checked(client.post(rejected_base + '/resume'))
    return {
        'orchestrator': completed.get('orchestrator'), 'checkpoint': completed.get('checkpoint'),
        'initial': initial.get('status'), 'initial_nodes': sorted(initial.get('results', {})),
        'initial_data_first': bool(initial_trace) and initial_trace[0].get('node') == 'data',
        'self_review': self_review.status_code, 'preapproval': preapproval.get('status'),
        'preapproval_no_report': 'report' not in preapproval.get('results', {}),
        'foreign_resume': foreign_resume.status_code, 'foreign_read': foreign_read.status_code,
        'approved': approved.json().get('decision'), 'repeated_review': repeated_review.status_code,
        'completed': completed.get('status'), 'report_last': bool(completed_trace) and completed_trace[-1].get('node') == 'report',
        'resume_nodes': {item['node']: item['status'] for item in completed_trace},
        'replay_reuses_all': len(replay.get('trace', [])) == 5 and all(
            item['status'] == 'reused' and item['attempts'] == 1 for item in replay['trace']),
        'persisted': persisted == completed, 'revenue': [row['revenue'] for row in values.get('analysis', [])],
        'batch_linked': values.get('report', {}).get('sources', {}).get('batch_ids') == [batch],
        'rejected': rejected.json().get('decision'), 'rejected_resume': denied.status_code,
    }


def harness_faults(directory):
    from agents.harness import Harness

    path = directory / 'isolated-checkpoint.sqlite'
    harness = Harness(path)
    barrier = threading.Barrier(3, timeout=3)

    def specialist(query, results):
        if results.get('data') != 'seed':
            raise RuntimeError('Dependency missing')
        barrier.wait()
        return 'barrier-passed'

    def report(query, results):
        return sorted(results)

    tools = {role: specialist for role in SPECIALISTS}
    tools.update(data=lambda q, p: 'seed', report=report)
    parallel = harness.run('parallel', 'synthetic-org', QUERY, tools)

    release, returned = threading.Event(), threading.Event()

    def late(query, results):
        release.wait(3)
        returned.set()
        return 'expired-response'

    timeout_tools = {role: (lambda q,p: 'ok') for role in SPECIALISTS}
    timeout_tools.update(data=tools['data'], report=report, analysis=late)
    try:
        timed = harness.run('timeout', 'synthetic-org', QUERY, timeout_tools,
                            selected_roles=['analysis'], max_attempts=1, tool_timeout=.08)
    finally:
        release.set()
    late_returned = returned.wait(3)
    with closing(sqlite3.connect(path)) as db:
        checkpoint = db.execute("SELECT status,result FROM harness_nodes WHERE task='timeout' AND node='analysis'").fetchone()
    timeout_tools['analysis'] = lambda q,p: 'replacement-response'
    recovered = Harness(path).run('timeout', 'synthetic-org', QUERY, timeout_tools, selected_roles=['analysis'])
    recovery = {item['node']: [item['status'], item['attempts']] for item in recovered['trace']}
    return {'parallel': parallel['status'], 'barrier_passed': all(
                parallel['results'].get(role) == 'barrier-passed' for role in SPECIALISTS),
            'report_saw_dependencies': parallel['results'].get('report'),
            'timeout': timed['status'], 'late_returned': late_returned,
            'late_not_checkpointed': checkpoint == ('failed', None), 'recovered': recovered['status'],
            'replacement': recovered['results'].get('analysis'), 'recovery': recovery}


TOOL_NAMES = ('get_batch_quality','get_budget_execution','get_data_quality','get_lineage',
              'get_metric_definition','get_report_evidence','query_finance_metrics','review_financial_risks')
LIST_TOOLS = {'get_budget_execution', 'get_lineage', 'get_metric_definition', 'query_finance_metrics'}


async def mcp_calls(directory, dependency_path, base, token, batch):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    # Configure the standard opener before importing the unmodified business MCP entry point.
    fallback = dependency_path.split(os.pathsep)[-1]
    bootstrap = ("import runpy,site,sys,urllib.request as u\n"
                 "if sys.platform=='win32': site.addsitedir(sys.argv[1])\n"
                 "class NoRedirect(u.HTTPRedirectHandler):\n"
                 " def redirect_request(self,*a,**k): return None\n"
                 "u.install_opener(u.build_opener(u.ProxyHandler({}),NoRedirect()))\n"
                 "runpy.run_module('mcp_servers.finance',run_name='__main__')")
    env = dict(os.environ, FINAGENT_API_BASE=base, FINAGENT_TOKEN=token,
               PYTHONPATH=dependency_path, PYTHONDONTWRITEBYTECODE='1')
    inputs = {name: QUERY for name in TOOL_NAMES}
    inputs.update(get_batch_quality={'batch_id': batch}, get_data_quality={'batch_id': batch},
                  get_metric_definition={'question': '经营利润'})
    results = {}
    parameters = StdioServerParameters(command=sys.executable, args=['-B','-c',bootstrap,fallback],
                                        env=env,cwd=str(directory))
    async with asyncio.timeout(12), stdio_client(parameters) as streams:
        async with ClientSession(*streams) as session:
            await session.initialize()
            tools = sorted(item.name for item in (await session.list_tools()).tools)
            for name in TOOL_NAMES:
                response = await session.call_tool(name, inputs[name])
                if response.is_error:
                    results[name] = None
                    continue
                value = response.structured_content
                if value is None:
                    blocks = [json.loads(block.text) for block in response.content]
                    if len(blocks) == 1 and (name not in LIST_TOOLS or isinstance(blocks[0], list)
                                             or set(blocks[0]) == {'result'}):
                        value = blocks[0]
                    elif name in LIST_TOOLS:
                        value = blocks
                    else:
                        raise ValueError('Unexpected MCP content blocks')
                results[name] = value['result'] if isinstance(value, dict) and set(value) == {'result'} else value
    return tools, results


def mcp_chain(client, login, batch, directory, dependencies, evidence, http_events):
    registration = checked(client.post('/api/v1/finance/registers', json={
        'external_id': 'synthetic-mcp-budget', 'kind': 'budget', 'period': '2026-01',
        'department': 'D01', 'amount': '1.00', 'data_kind': 'simulated'}))
    if registration.status_code != 201:
        return {'registration': registration.status_code}
    fallback = str(Path(dependencies).with_name('ci-clean-runtime'))
    if sys.platform == 'win32':
        site.addsitedir(fallback)
    dependency_path = os.pathsep.join([dependencies, fallback])
    base = str(client.base_url).rstrip('/')
    observed = {}
    statuses = {}
    for scope, token in [('own',login('reader-a')),('other',login('reader-b')),('invalid','synthetic-invalid')]:
        started = time.monotonic()
        offset = len(http_events)
        tools, result = asyncio.run(mcp_calls(directory,dependency_path,base,token,batch))
        statuses[scope] = sorted(item['status'] for item in http_events[offset:])
        evidence.append({'scope': scope,'elapsed_ms': round((time.monotonic()-started)*1000),
                         'tools_invoked': len(result),'server_events':http_events[offset:]})
        observed[scope] = result
        if tools != list(TOOL_NAMES):
            return {'discovered': tools}
    own, other, invalid = (observed[scope] for scope in ('own','other','invalid'))
    metrics = own['query_finance_metrics'] or []
    lineage = own['get_lineage'] or []
    reports = own['get_report_evidence'] or {}
    definitions = own['get_metric_definition'] or []
    budgets = own['get_budget_execution'] or []
    risks = (own['review_financial_risks'] or {}).get('items',[])
    return {'tools': list(TOOL_NAMES), 'http_statuses':statuses,'own_revenue': [row['revenue'] for row in metrics],
            'lineage_bound': len(lineage)==1 and lineage[0]['batch_ids']==[batch],
            'report_bound': bool(metrics) and reports.get('metrics')==metrics and reports['sources'][0]['batch_ids']==[batch],
            'definition_ids': [row['id'] for row in definitions],
            'definition_hash_valid': bool(definitions) and all(
                hashlib.sha256(row['text'].encode()).hexdigest()==row['content_sha256'] for row in definitions),
            'budget': [[row['department'],row['budget'],row['actual']] for row in budgets],
            'rejected_risk_bound': any(row.get('rule')=='data_quality_rejected' and
                                       row.get('batch_id')==batch and row.get('rejected_rows')==1 for row in risks),
            'quality': [[(own[name] or {}).get('accepted_rows'),(own[name] or {}).get('rejected_rows')]
                        for name in ('get_batch_quality','get_data_quality')],
            'other_no_data': other['query_finance_metrics']==[] and other['get_lineage']==[] and
            other['get_budget_execution']==[] and (other['get_report_evidence'] or {}).get('metrics')==[] and
            (other['review_financial_risks'] or {}).get('items')==[],
            'other_denied_quality': other['get_batch_quality'] is None and other['get_data_quality'] is None,
            'invalid_denied': sorted(name for name,value in invalid.items() if value is None),
            'local_definition_credential_independent': bool(definitions) and definitions==other['get_metric_definition']==invalid['get_metric_definition']}


def leased_recovery(client, login, core, identity, organization, directory):
    import leased_jobs as jobs

    route = '/api/v1/durable-jobs'
    plan = {'kind':'report','input':QUERY,'max_attempts':3}
    created = checked(client.post(route,json=plan))
    if created.status_code != 202:
        return {'create': created.status_code}
    identifier = created.json()['id']
    database = identity.tenant_engine(organization)
    first = jobs.claim(database,organization,lease=30)
    occupied = jobs.claim(database,organization,lease=30)
    # Simulate an interrupted owner whose lease expired without publishing.
    with database.begin() as connection:
        connection.execute(jobs.t.update().where(jobs.t.c.id==identifier).values(expires=0))
    second = jobs.claim(database,organization,lease=30)
    if not first or not second:
        return {'first_claim': bool(first),'reclaim': bool(second)}
    stale = jobs.finish(database,organization,identifier,first[1],{'late':True})
    committed = jobs.finish(database,organization,identifier,second[1],{'synthetic':'committed'})
    completed = checked(client.get(route+'/'+identifier)).json()
    cancelled = checked(client.post(route,json=plan)).json()
    claimed = jobs.claim(database,organization,lease=30)
    cancelled_id = cancelled['id']
    stopped = checked(client.post(route+'/'+cancelled_id+'/cancel')).json()
    late_cancel = jobs.finish(database,organization,cancelled_id,claimed[1],{'late':True}) if claimed else None
    login('admin-b')
    foreign = checked(client.get(route+'/'+identifier))
    backup = directory/'restore.sqlite'
    with closing(sqlite3.connect(database.url.database)) as original, closing(sqlite3.connect(backup)) as copy:
        original.backup(copy)
    restored_db = core.engine('sqlite:///'+backup.as_posix())
    try:
        restored = jobs.get(restored_db,organization,identifier)
        restored_cancel = jobs.get(restored_db,organization,cancelled_id)
    finally:
        restored_db.dispose()
    return {'first_claim_matches':first[0]==identifier,'duplicate_claim_denied':occupied is None,
            'reclaim_new_owner': second[0]==identifier and second[1]!=first[1],
            'stale_finish_denied':not stale,'new_finish':committed,'status':completed.get('status'),
            'attempts':completed.get('attempts'),'result':completed.get('result'),
            'cancel_status':stopped.get('status'),'cancel_late_denied':late_cancel is False,
            'foreign':foreign.status_code,'restore_completed_matches':restored==completed,
            'restore_cancelled_matches':restored_cancel==stopped}


def briefing(client, login, batch):
    route = '/api/v1/briefing-schedules'
    schedule = {'id':'synthetic-briefing','currency':'CNY','hour':9}
    created = checked(client.post(route,json=schedule))
    conflict = checked(client.post(route,json={**schedule,'hour':10}))
    tick = route+'/synthetic-briefing/tick'
    first = checked(client.post(tick,json={'date':'2026-01-10'})).json()
    replay = checked(client.post(tick,json={'date':'2026-01-10'})).json()
    next_day = checked(client.post(tick,json={'date':'2026-01-11'})).json()
    login('admin-b')
    foreign = checked(client.post(tick,json={'date':'2026-01-10'}))
    return {'created':created.status_code,'conflict':conflict.status_code,
            'daily_replay':bool(first.get('id')) and first==replay,'next_distinct':bool(next_day.get('id')) and next_day.get('id')!=first.get('id'),
            'status':first.get('status'),'notification':first.get('notification'),'foreign':foreign.status_code,
            'snapshot':[[row.get('revenue'),row.get('batch_ids')==[batch]]
                        for row in first.get('snapshot',{}).get('metrics',[])]}


def process_recovery(client, identity, organization, directory, batch, evidence):
    """Abrupt exit of a disposable lease owner, followed by a new real worker."""
    route = '/api/v1/durable-jobs'
    created = checked(client.post(route,json={'kind':'report','input':QUERY,'max_attempts':3}))
    if created.status_code != 202:
        return {'create':created.status_code}
    identifier = created.json()['id']
    database = identity.tenant_engine(organization)
    env = dict(os.environ,PYTHONPATH=os.pathsep.join(path for path in sys.path if path))
    bootstrap = (
        "import json,os,sys,app,leased_jobs as jobs\n"
        "db=app.engine(sys.argv[1]); org=sys.argv[2]\n"
        "if sys.argv[3]=='claim':\n"
        " item=jobs.claim(db,org,lease=3)\n"
        " print(json.dumps({'job':item[0],'pid':os.getpid()}),flush=True)\n"
        " os._exit(23)\n"
        "print(json.dumps({'ran':jobs.run_once(db,org),'pid':os.getpid()}),flush=True)\n"
        "db.dispose()\n"
    )
    def worker(mode):
        return subprocess.run([sys.executable,'-B','-c',bootstrap,str(database.url),organization,mode],
                              cwd=directory,env=env,capture_output=True,text=True,encoding='utf-8',timeout=12)
    crashed = worker('claim')
    if crashed.returncode != 23:
        raise RuntimeError('Disposable lease owner did not reach the crash point')
    claim = json.loads(crashed.stdout)
    interrupted = checked(client.get(route+'/'+identifier)).json()
    delay = max(0,interrupted['expires']-time.time()+.05)
    if delay > 4:
        raise RuntimeError('Unexpected lease expiry')
    time.sleep(delay)
    recovered = worker('recover')
    if recovered.returncode:
        raise RuntimeError('Replacement worker failed to start')
    replacement = json.loads(recovered.stdout)
    completed = checked(client.get(route+'/'+identifier)).json()
    report = (completed.get('result') or {}).get('report','')
    evidence.append({'first_pid':claim['pid'],'replacement_pid':replacement['pid'],'first_exit_code':crashed.returncode})
    return {'crash_exit':crashed.returncode,'claimed_expected_job':claim['job']==identifier,
            'interrupted_status':interrupted.get('status'),'interrupted_attempts':interrupted.get('attempts'),
            'interrupted_has_no_result':interrupted.get('result') is None,
            'different_process':claim['pid']!=replacement['pid'],'replacement_ran':replacement.get('ran'),
            'final_status':completed.get('status'),'final_attempts':completed.get('attempts'),
            'report_linked':'收入 100.00' in report and batch in report}
