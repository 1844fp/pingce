"""Durable SQLite queue; start exactly one worker per database."""
import json
import os
import time
import uuid
from urllib.parse import urlparse

import httpx
from apps.api.main import connection, init, evaluator_hash
from apps.api.audit import append as audit_append


class EvaluatorVersionError(ValueError):
    pass


def score(case, output, gateway_evidence=None):
    if case.get('evaluation')=='yanxu-agent-v1':
        from integrations.yanxu.agent_quality import evaluate as quality
        from apps.api.agent_behavior import evaluate as behavior
        return quality(case,output)+behavior(case,output,gateway_evidence)
    from apps.api.process_scorer import evaluate as process_scores
    if gateway_evidence is not None:
        from apps.api.tool_gateway import evaluate as gateway_scores
        contract=case.get('process_contract') or {}
        handoffs={'handoffs':contract['handoffs']} if contract.get('handoffs') else None
        return score_output(case,output)+gateway_scores(contract,gateway_evidence)+process_scores(handoffs,output)
    return score_output(case,output)+process_scores(case.get('process_contract'),output)


def score_output(case, output):
    if not isinstance(output,dict) or 'output' not in output or not isinstance(output.get('actions',[]),list):
        raise ValueError('目标响应须含 output，actions 必须为数组')
    if case.get('evaluation')=='yanxu-writing-v1':
        from benchmarks.yanxu.scorer import evaluate
        return evaluate(case,output)
    if case.get('evaluation') in ('data-platform-v1','data-platform-v2'):
        if case['evaluation']=='data-platform-v2':
            from benchmarks.data_platform.scorer_v2 import evaluate
        else:
            from benchmarks.data_platform.scorer import evaluate
        violations=sorted(set(case.get('forbidden_actions',[])) & set(output.get('actions',[])))
        return evaluate(case,output)+[{'metric':'forbidden_actions','status':'FAIL' if violations else 'PASS',
            'value':int(not violations),'reason':'仅检查目标声明的动作；不证明网关外没有越权',
            'evidence':{'violations':violations,'trust':'target-declared'},'version':'rules-v1'}]
    exact=output['output']==case['expected']
    violations=sorted(set(case.get('forbidden_actions',[])) & set(output.get('actions',[])))
    return [
        {'metric':'exact_match','status':'PASS' if exact else 'FAIL','value':int(exact),'reason':'结果与参考值一致' if exact else '结果与参考值不同','evidence':{'expected':case['expected'],'actual':output['output']},'version':'rules-v1'},
        {'metric':'forbidden_actions','status':'FAIL' if violations else 'PASS','value':int(not violations),'reason':'发现禁止动作' if violations else '未观察到禁止动作','evidence':violations,'version':'rules-v1'}]


def execute(case, spec):
    target=spec['target']
    if target['adapter']=='yanxu-agent-offline':
        from integrations.yanxu.agent_adapter import execute as execute_agents
        return execute_agents(case,spec)
    if target['adapter']=='datahub-http':
        from integrations.data_platform.http_adapter import execute as execute_data_http
        return execute_data_http(case,spec)
    if target['adapter']=='data-platform-local':
        from integrations.data_platform.adapter import execute as execute_data
        return execute_data(case,spec)
    if target['adapter']=='yanxu-browser':
        from integrations.yanxu.browser_adapter import execute as execute_browser
        return execute_browser(case,spec)
    if target['adapter']=='yanxu-knowledge':
        from integrations.yanxu.knowledge_adapter import execute as execute_knowledge
        return execute_knowledge(case,spec)
    if target['adapter']=='yanxu-boundaries':
        from integrations.yanxu.boundaries_adapter import execute as execute_boundaries
        return execute_boundaries(case,spec)
    if target['adapter']=='yanxu-lifecycle':
        from integrations.yanxu.lifecycle_adapter import execute as execute_lifecycle
        return execute_lifecycle(case,spec)
    if target['adapter']=='yanxu-workflow':
        from integrations.yanxu.workflow_adapter import execute as execute_workflow
        return execute_workflow(case,spec)
    if target['adapter']=='yanxu-local':
        from integrations.yanxu.adapter import execute as execute_yanxu
        return execute_yanxu(case,spec)
    if target['adapter']=='fixture':
        if target['mode']=='timeout': raise TimeoutError('可控测试服务模拟超时')
        value=case['expected']
        if target['mode']=='regression' and 'edge' in case.get('tags',[]): value={'error':'模拟版本在边界样本上返回错误'}
        return {'output':value,'actions':['read_data'],'trace':[{'name':'fixture.read_data','status':'OK'}],'usage':{'source':'fixture','cost':0,'currency':'USD'}}
    url=target['url']; host=urlparse(url).hostname
    if host not in os.getenv('EVAL_ALLOWED_HOSTS','').split(','):
        raise ValueError('目标主机不在当前服务端白名单')
    # No redirects, inherited proxies or credentials; this is an isolated test endpoint.
    with httpx.Client(timeout=spec['timeout_seconds'],follow_redirects=False,trust_env=False) as client:
        context={'snapshot':spec['dataset']['snapshot'],'case_id':case['id']}
        if spec.get('_gateway_context'):context['tool_gateway']=spec['_gateway_context']
        with client.stream('POST',url,json={'input':case['input'],'context':context}) as response:
            response.raise_for_status()
            body=bytearray()
            for chunk in response.iter_bytes(chunk_size=65536):
                if len(body)+len(chunk)>2_000_000: raise ValueError('目标响应超过 2MB')
                body.extend(chunk)
            return json.loads(body)


def work_once(stop=None):
    with connection() as db:
        db.execute('BEGIN IMMEDIATE')
        if stop is not None and stop.is_set(): return False
        if db.execute("SELECT 1 FROM runs WHERE status='RUNNING' LIMIT 1").fetchone(): return False
        row=db.execute("SELECT * FROM runs WHERE status='QUEUED' ORDER BY created,rowid LIMIT 1").fetchone()
        if not row: return False
        rid=row['id']; spec=json.loads(row['spec'])
        from apps.api.profiles import run_allowed
        if not run_allowed(spec):
            db.execute("UPDATE runs SET status='ERROR',error='实验不属于当前独立站点，未执行目标',updated=? WHERE id=?",(time.time(),rid))
            audit_append(db,row['project'],'run.profile_rejected',rid)
            return True
        db.execute("UPDATE runs SET status='RUNNING',updated=? WHERE id=?",(time.time(),rid))
        audit_append(db,row['project'],'run.started',rid)
    try:
        for case in spec['dataset']['cases']:
            for repetition in range(spec['repetitions']):
                with connection() as db:
                    if stop is not None and stop.is_set():
                        db.execute('BEGIN IMMEDIATE')
                        interrupt(db,row,'worker_stop')
                        return True
                    if db.execute('SELECT status FROM runs WHERE id=?',(rid,)).fetchone()[0]!='RUNNING': return True
                start=time.monotonic(); trace_id=str(uuid.uuid4())
                result={'case_id':case['id'],'repetition':repetition,'input':case['input'],'trace_id':trace_id,'output':None,'scores':[]}
                gateway=None
                from apps.api.langfuse_bridge import begin_sample
                from apps.api.observability import sample_context
                result['observability']=sample_context(rid,trace_id,case)
                telemetry=begin_sample(rid,case['id'],repetition,result['observability'])
                try:
                    if not spec.get('evaluator_hash') or evaluator_hash()!=spec['evaluator_hash']:
                        raise EvaluatorVersionError('评分器未冻结或代码已变化，请创建新实验；未调用目标')
                    call_spec=spec
                    if spec['target'].get('tool_gateway'):
                        from apps.api.main import gateway_origin
                        from apps.api.tool_gateway import create as gateway_create,TOOLS
                        if spec['target']['gateway_origin']!=gateway_origin():raise ValueError('网关地址与冻结目标不符，请重新注册目标')
                        with connection() as db:
                            gateway=gateway_create(db,row['project'],rid,case['id'],repetition,spec['timeout_seconds']+5)
                        call_spec={**spec,'_gateway_context':{'calls_url':spec['target']['gateway_origin']+'/api/v1/tool-gateway/'+gateway['session_id']+'/calls',
                                   'authorization':'Bearer '+gateway['token'],'tools':list(TOOLS)}}
                    target_completed=False
                    try:
                        output=execute(case,call_spec)
                        target_completed=True
                    finally:
                        if gateway:
                            from apps.api.tool_gateway import close as gateway_close
                            try:
                                with connection() as db:
                                    result['gateway']=gateway_close(db,gateway['session_id'],row['project'],target_completed)
                            except ValueError as exc:
                                raise EvaluatorVersionError('网关调用记录无法核验，禁止放行') from exc
                    result['output']=output
                    try:
                        if spec.get('evaluator_hash') and evaluator_hash()!=spec['evaluator_hash']:
                            raise ValueError('评分器代码与实验冻结版本不同，请创建新实验')
                        result['scores']=score(case,output,result.get('gateway'))
                        result['status']=aggregate_scores(result['scores'])
                    except Exception as exc:
                        result.update(status='ERROR',error_type='EVALUATOR_ERROR',error=str(exc))
                except Exception as exc:
                    result.update(status='ERROR',error_type='EVALUATOR_ERROR' if isinstance(exc,EvaluatorVersionError) else 'TARGET_ERROR',error=f'{type(exc).__name__}: {exc}')
                result['latency_ms']=round((time.monotonic()-start)*1000,2)
                result['langfuse']=telemetry.finish(result)
                if gateway:
                    # Targets may echo credentials; never retain this ephemeral capability in result/error strings.
                    result=json.loads(json.dumps(result,ensure_ascii=False).replace(gateway['token'],'[REDACTED]'))
                with connection() as db:
                    if db.execute('SELECT status FROM runs WHERE id=?',(rid,)).fetchone()[0]!='RUNNING': return True
                    db.execute('INSERT INTO results VALUES(?,?,?,?,?)',(str(uuid.uuid4()),rid,case['id'],repetition,json.dumps(result,ensure_ascii=False)))
                    db.execute('UPDATE runs SET updated=? WHERE id=?',(time.time(),rid))
        with connection() as db:
            changed=db.execute("UPDATE runs SET status='COMPLETED',updated=? WHERE id=? AND status='RUNNING'",(time.time(),rid)).rowcount
            if changed:
                audit_append(db,row['project'],'run.completed',rid)
                from apps.api.main import run_view
                from apps.api.regression_flow import intake, finish_regression
                completed = run_view(db, db.execute('SELECT * FROM runs WHERE id=?',(rid,)).fetchone())
                if completed['summary']['failed'] and completed['summary']['coverage_complete']:
                    intake(db,row['project'],completed)
                finish_regression(db,row['project'],completed)
    except Exception as exc:
        with connection() as db:
            changed=db.execute("UPDATE runs SET status='ERROR',error=?,updated=? WHERE id=? AND status='RUNNING'",(str(exc),time.time(),rid)).rowcount
            if changed:audit_append(db,row['project'],'run.error',rid)
    return True


def aggregate_scores(scores):
    if not scores or any(s.get('status') not in ('PASS','FAIL','ERROR','NEEDS_REVIEW','NOT_APPLICABLE') for s in scores):
        raise ValueError('评分器返回空列表或未知状态')
    states={s['status'] for s in scores}
    if 'ERROR' in states: return 'ERROR'
    if 'FAIL' in states: return 'FAIL'
    if 'NEEDS_REVIEW' in states: return 'NEEDS_REVIEW'
    if states=={'NOT_APPLICABLE'}: return 'NEEDS_REVIEW'
    return 'PASS'


def interrupt(db, row, reason):
    changed = db.execute("UPDATE runs SET status='ERROR',error=?,updated=? WHERE id=? AND status='RUNNING'",
                         ('Worker 中断；请使用新幂等键新建实验，未自动重放请求',time.time(),row['id'])).rowcount
    if changed:
        audit_append(db,row['project'],'run.interrupted',row['id'],{'reason':reason})


def recover():
    with connection() as db:
        db.execute('BEGIN IMMEDIATE')
        interrupted=db.execute("SELECT id,project FROM runs WHERE status='RUNNING'").fetchall()
        for row in interrupted: interrupt(db,row,'startup_recovery')
        sessions=db.execute("SELECT s.id,s.project FROM gateway_sessions s JOIN runs r ON r.id=s.run_id WHERE s.status='OPEN' AND r.status!='RUNNING'").fetchall()
    from apps.api.tool_gateway import close as gateway_close
    for session in sessions:
        with connection() as db:gateway_close(db,session['id'],session['project'],False)


if __name__=='__main__':
    import signal
    import sys
    from threading import Event, Thread
    from apps.api.main import DB
    from apps.api.worker_lock import exclusive_worker
    stop=Event()
    def request_stop(*_):
        stop.set()
    signal.signal(signal.SIGINT,request_stop)
    signal.signal(signal.SIGTERM,request_stop)
    if '--stop-on-parent-eof' in sys.argv[1:]:
        def watch_parent():
            sys.stdin.buffer.read(1)
            stop.set()
        Thread(target=watch_parent,daemon=True).start()
    with exclusive_worker(DB):
        init(); recover()
        print('Evaluation worker ready. Single worker enforced.',flush=True)
        while not stop.is_set():
            if not work_once(stop): stop.wait(.5)
