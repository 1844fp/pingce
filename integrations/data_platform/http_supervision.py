"""Exercise the unmodified local briefing supervisor against a disposable tenant."""
import hashlib
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from http_workbench import checked


def supervise(client, core, identity, organization, directory, evidence):
    sys.path.insert(0, str(directory/'infrastructure'))
    import briefing_supervisor as supervisor
    import cfo_briefings as briefings

    database = identity.tenant_engine(organization)
    day = datetime.now(ZoneInfo('Asia/Shanghai')).date().isoformat()
    common = dict(posting_date=day,voucher_no='SCHEDULE-SEED',currency='CNY',department_code='D01')
    rows = [dict(common,line_no=1,account_code='1002',debit='123.45',credit='0'),
            dict(common,line_no=2,account_code='6001',debit='0',credit='123.45')]
    digest = hashlib.sha256(json.dumps(rows,sort_keys=True).encode()).hexdigest()
    batch = core.ingest(database,rows,digest,'synthetic-briefing',kind='simulated',trusted_bootstrap=True)
    if batch['accepted_rows'] != 2:
        raise RuntimeError('Briefing seed rejected')
    route = '/api/v1/briefing-schedules'
    response = checked(client.post(route,json={'id':'isolated-daily','currency':'CNY','hour':0}))
    if response.status_code != 201:
        return {'registration':response.status_code}

    directory.joinpath('work').mkdir(exist_ok=True)
    state = directory/'work/supervisor-state'
    config = 'work/supervisor.json'
    (directory/config).write_text(json.dumps({
        'database':Path(database.url.database).relative_to(directory).as_posix(),
        'organization':organization,'state_dir':'work/supervisor-state',
        'interval_seconds':1,'heartbeat_seconds':.1,'backoff_seconds':.2,
        'max_backoff_seconds':1,'stop_timeout_seconds':3}),encoding='utf-8')
    state_file = state/'state.json'
    command = [sys._base_executable,str(directory/'infrastructure/briefing_supervisor.py')]
    env = dict(os.environ,PYTHONPATH=os.pathsep.join(path for path in sys.path if path),
               PYTHONDONTWRITEBYTECODE='1')
    flags = subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0
    run_deadline = time.monotonic()+27

    def cli(action):
        return subprocess.run([*command,action,'--config',config],cwd=directory,env=env,
                              capture_output=True,creationflags=flags,
                              timeout=max(.1,min(8,run_deadline-time.monotonic())))

    def wait(predicate):
        deadline = min(run_deadline,time.monotonic()+10)
        while time.monotonic()<deadline:
            if value := predicate():
                return value
            time.sleep(.05)
        raise RuntimeError('Isolated briefing supervisor did not reach the expected state')

    def info():
        return supervisor.read(state_file)

    def briefs():
        with database.connect() as connection:
            return [json.loads(row[0]) for row in connection.execute(
                briefings.briefs.select().with_only_columns(briefings.briefs.c.payload)
                .where(briefings.briefs.c.organization==organization))]

    def waiting():
        heartbeat = supervisor.read(state/'child-heartbeat.json')
        current = info()
        return (heartbeat.get('phase')=='waiting' and heartbeat.get('token')==current.get('token')
                and supervisor.owned(current.get('child',{})))

    def start(log):
        return subprocess.Popen([*command,'run','--config',config],cwd=directory,env=env,
                                stdout=log,stderr=log,creationflags=flags)

    state.mkdir()
    parent = None
    with (state/'supervisor.log').open('ab') as log:
        try:
            parent = start(log)
            first = wait(lambda: briefs() if waiting() else None)
            initial = info()
            old_worker = initial['child']
            duplicate = cli('start')
            killed = supervisor.terminate(old_worker,3)
            recovered = wait(lambda: info() if info().get('restarts',0)>=1
                             and info().get('child',{}).get('pid') not in (None,old_worker['pid'])
                             and waiting() else None)
            status = cli('status')
            if status.returncode:
                raise RuntimeError('Isolated supervisor status failed')
            running = json.loads(status.stdout)
            owned_parent = recovered['supervisor']
            if owned_parent['pid'] != parent.pid or not supervisor.terminate(owned_parent,3):
                raise RuntimeError('Isolated supervisor identity could not be verified')
            parent.wait(3)
            wait(lambda: not supervisor.owned(recovered['child']))
            parent = start(log)
            restarted = wait(lambda: info() if info().get('supervisor',{}).get('pid')==parent.pid
                             and waiting() else None)
            stopped = cli('stop')
            parent.wait(6)
            end = info()
            events = [json.loads(line)['event'] for line in (state/'events.jsonl').read_text(encoding='utf-8').splitlines()]
            final = briefs()
            evidence.append({'day':day,'seed_sha256':digest,'initial_worker_pid':old_worker['pid'],
                             'replacement_worker_pid':recovered['child']['pid'],
                             'initial_supervisor_pid':owned_parent['pid'],'replacement_supervisor_pid':parent.pid})
            return {'worker_terminated':killed,'worker_restarted':recovered['restarts']>=1,
                    'duplicate_rejected':duplicate.returncode!=0,'healthy_status':running['supervisor_running']
                    and running['worker_running'] and running['heartbeat']>initial['heartbeat'],
                    'parent_restarted':restarted['supervisor']['pid']!=owned_parent['pid'],
                    'one_daily_record':len(first)==1 and final==first,'status':end['status'],
                    'graceful_stop':stopped.returncode==0 and end['forced'] is False
                    and not supervisor.owned(end['child']),
                    'events_valid':events.count('supervisor_started')==2 and 'worker_exited' in events
                    and events[-1]=='supervisor_stopped',
                    'notification':first[0].get('notification'),
                    'source_bound':any(row.get('revenue')=='123.45' and batch['batch_id'] in row['batch_ids']
                                       for row in first[0].get('snapshot',{}).get('metrics',[]))}
        finally:
            if parent is not None and parent.poll() is None:
                current = info()
                if current.get('supervisor',{}).get('pid')==parent.pid:
                    supervisor.request(state/'stop.json',current['token'])
                    try:
                        parent.wait(7)
                    except subprocess.TimeoutExpired:
                        supervisor.terminate(current['supervisor'],3)
                else:
                    parent.terminate()
                    parent.wait(3)
            child = info().get('child',{})
            if supervisor.owned(child):
                supervisor.terminate(child,3)
