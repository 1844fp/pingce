"""Project-scoped issue intake, frozen regression cases and verified replay history."""
import hashlib
import json
import time
from typing import Literal
from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

router = APIRouter(prefix='/api/v1')


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(',', ':')).encode()).hexdigest()


def put(db, project, kind, key, name, body):
    from apps.api.audit import append
    identifier = fingerprint([project,kind,key])
    added = db.execute('INSERT OR IGNORE INTO resources VALUES(?,?,?,?,?,?)',
                       (identifier,project,kind,name,json.dumps(body,ensure_ascii=False),time.time())).rowcount
    if added:
        append(db,project,kind+'.created',identifier,{'kind':kind})
    return identifier


def intake(db, project, run):
    if not run['summary']['coverage_complete'] or run['status'] != 'COMPLETED':
        raise HTTPException(409,'任务证据未齐')
    failed = [r for r in run['results'] if r['status'] in ('FAIL','ERROR')]
    if not failed:
        raise HTTPException(409,'没有确认失败的用例')
    spec = run['spec']
    ids = {r['case_id'] for r in failed}
    body = dict(spec['dataset'],name=run['name']+' · 失败回归集',source_run_id=run['id'],
                cases=[c for c in spec['dataset']['cases'] if c['id'] in ids])
    frozen = put(db,project,'dataset',[run['id'],fingerprint(body)],body['name'],body)
    issues = []
    for case in body['cases']:
        rows = [r for r in failed if r['case_id']==case['id']]
        basis = {'case_sha256':fingerprint(case),'case_id':case['id'],
                 'adapter':spec['target']['adapter'],'evaluator_hash':spec['evaluator_hash'],
                 'evaluator_version':spec['evaluator_version'],'repetitions':spec['repetitions']}
        metrics = sorted({s['metric'] for r in rows for s in r.get('scores',[]) if s.get('status') in ('FAIL','ERROR')})
        key = dict(basis,failed_metrics=metrics,error_types=sorted({r['error_type'] for r in rows if r.get('error_type')}))
        issue = put(db,project,'badcase',key,case['id'],key)
        previous=db.execute("SELECT kind,body FROM resources WHERE project=? AND name=? AND kind IN ('badcase-replay','badcase-closure','badcase-observation') ORDER BY created DESC,rowid DESC LIMIT 1",
                            (project,issue)).fetchone()
        recurrence=previous and json.loads(previous['body']).get('state') in ('CLOSED','REGRESSION_PASSED','REOPENED')
        observation = dict(issue_id=issue,run_id=run['id'],dataset_id=frozen,
                           state='REOPENED' if recurrence else 'OBSERVED',
                           evidence=[{'status':r['status'],'trace_id':r.get('trace_id'),'repetition':r['repetition']} for r in rows])
        put(db,project,'badcase-observation',[issue,run['id'],frozen],issue,observation)
        issues.append(issue)
    return {'id':frozen,'name':body['name'],'body':body,'issue_ids':issues}


class Replay(BaseModel):
    run_id: str = Field(min_length=1,max_length=100)
    owner: str = Field(min_length=1,max_length=80,pattern=r'\S')


def finish_regression(db,project,completed):
    """Record verified replays or explain why a replay cannot establish recovery."""
    if not completed['spec']['dataset'].get('source_run_id'):
        return
    issues=db.execute("SELECT DISTINCT name FROM resources WHERE project=? AND kind='badcase-observation' AND json_extract(body,'$.dataset_id')=?",
                      (project,completed['spec']['dataset_id'])).fetchall()
    for issue, in issues:
        try:
            verify_in_db(db,issue,Replay(owner='evaluation-worker',run_id=completed['id']),project,completed)
        except HTTPException as exc:
            if exc.status_code!=409:
                raise
            put(db,project,'badcase-replay',[issue,completed['id'],'UNVERIFIED'],issue,
                dict(issue_id=issue,run_id=completed['id'],state='UNVERIFIED',reason=exc.detail,release_approved=False))


@router.post('/badcases/{issue}/verify')
def verify(issue:str, data:Replay,x_project:str=Header(default='default')):
    from apps.api.main import connection, run
    replay = run(data.run_id,x_project)
    with connection() as db:
        db.execute('BEGIN IMMEDIATE')
        return verify_in_db(db,issue,data,x_project,replay)


def verify_in_db(db,issue,data,x_project,replay):
    from apps.api.main import resource
    defect = resource(db,issue,x_project,'badcase')['body']
    spec = replay['spec']
    ds = resource(db,spec['dataset_id'],x_project,'dataset')['body']
    source_id = ds.get('source_run_id')
    if not source_id:
        raise HTTPException(409,'需要从失败运行冻结的回归集')
    source = db.execute('SELECT spec FROM runs WHERE id=? AND project=?',(source_id,x_project)).fetchone()
    if source is None:
        raise HTTPException(409,'原始运行不存在')
    source_spec = json.loads(source['spec'])
    case = next((c for c in ds['cases'] if c['id']==defect['case_id']),None)
    if not db.execute("SELECT 1 FROM resources WHERE project=? AND kind='badcase-observation' AND name=? AND json_extract(body,'$.dataset_id')=?",
                      (x_project,issue,spec['dataset_id'])).fetchone():
        raise HTTPException(409,'回归集未绑定该问题')
    if (fingerprint(case)!=defect['case_sha256'] or spec['target']['adapter']!=defect['adapter']
            or any(spec[k]!=defect[k] for k in ('evaluator_hash','evaluator_version','repetitions'))
            or spec['target']['revision']==source_spec['target']['revision']):
        raise HTTPException(409,'候选版本或冻结口径不匹配')
    if replay['status']!='COMPLETED' or not replay['summary']['coverage_complete']:
        raise HTTPException(409,'回放尚未完整执行')
    rows=[r for r in replay['results'] if r['case_id']==defect['case_id']]
    if any(r['status'] in ('FAIL','ERROR') for r in rows):
        state='REOPENED'
    elif rows and all(r['status']=='PASS' for r in rows) and replay['summary']['gate']=='PASS':
        state='REGRESSION_PASSED'
    else:
        state='NEEDS_REVIEW'
    record=dict(issue_id=issue,state=state,run_id=data.run_id,owner=data.owner,
                candidate=spec['target']['revision'],release_approved=False)
    identifier=put(db,x_project,'badcase-replay',[issue,data.run_id,state],issue,record)
    return resource(db,identifier,x_project,'badcase-replay')['body']


@router.get('/badcases/{issue}')
def history(issue:str,x_project:str=Header(default='default')):
    from apps.api.main import connection, resource
    with connection() as db:
        defect=resource(db,issue,x_project,'badcase')['body']
        records=db.execute("SELECT kind,body FROM resources WHERE project=? AND name=? AND kind IN ('badcase-observation','badcase-replay','badcase-triage','badcase-closure') ORDER BY created,rowid",(x_project,issue))
        return dict(issue=defect,history=[dict(kind=r['kind'],**json.loads(r['body'])) for r in records])


class Triage(BaseModel):
    owner: str = Field(min_length=1,max_length=80,pattern=r'\S')
    severity: Literal['low','medium','high','critical']
    cause: Literal['retrieval','citation','reasoning','tool','data','scorer','target','workflow','unknown']
    action: str = Field(min_length=1,max_length=300,pattern=r'\S')


@router.post('/badcases/{issue}/triage')
def triage(issue:str,data:Triage,x_project:str=Header(default='default')):
    from apps.api.main import connection,resource
    with connection() as db:
        db.execute('BEGIN IMMEDIATE')
        resource(db,issue,x_project,'badcase')
        form=data.model_dump()
        key=put(db,x_project,'badcase-triage',[issue,form],issue,form)
        return resource(db,key,x_project,'badcase-triage')


class Close(BaseModel):
    replay_run_id: str
    control_run_id: str


@router.post('/badcases/{issue}/close')
def close_issue(issue:str,data:Close,x_project:str=Header(default='default')):
    from apps.api.main import connection,resource,run_view
    with connection() as db:
        db.execute('BEGIN IMMEDIATE')
        resource(db,issue,x_project,'badcase')
        last=db.execute("SELECT kind,body FROM resources WHERE project=? AND name=? AND kind IN ('badcase-replay','badcase-observation') ORDER BY created DESC,rowid DESC LIMIT 1",(x_project,issue)).fetchone()
        if not last or last['kind']!='badcase-replay':
            raise HTTPException(409,'缺少最新回放凭证')
        replay=json.loads(last['body'])
        if replay['state']!='REGRESSION_PASSED' or replay['run_id']!=data.replay_run_id:
            raise HTTPException(409,'当前问题未通过指定版本回放')
        triaged=db.execute("SELECT body FROM resources WHERE project=? AND name=? AND kind='badcase-triage' ORDER BY created DESC,rowid DESC LIMIT 1",(x_project,issue)).fetchone()
        if not triaged:
            raise HTTPException(409,'缺少归因与负责人')
        def load_run(rid):
            row=db.execute('SELECT * FROM runs WHERE project=? AND id=?',(x_project,rid)).fetchone()
            if row is None:
                raise HTTPException(404,'运行不存在')
            return run_view(db,row)
        fixed=load_run(data.replay_run_id)['spec']
        source=load_run(fixed['dataset']['source_run_id'])
        control=load_run(data.control_run_id)
        if (control['summary']['gate']!='PASS' or control['spec']['dataset_id']!=source['spec']['dataset_id']
                or any(control['spec'][k]!=fixed[k] for k in ('target_id','evaluator_version','evaluator_hash','repetitions'))):
            raise HTTPException(409,'需要同一候选在原冻结队列上的完整通过凭证')
        reason=json.loads(triaged['body'])
        receipt=dict(state='CLOSED',issue_id=issue,owner=reason['owner'],candidate=replay['candidate'],
                     replay=data.replay_run_id,control=data.control_run_id,release_approved=False)
        key=put(db,x_project,'badcase-closure',[issue,data.replay_run_id,data.control_run_id],issue,receipt)
        return resource(db,key,x_project,'badcase-closure')['body']


@router.get('/runs/{rid}/decision-report')
def decision_report(rid:str,x_project:str=Header(default='default')):
    from apps.api.main import run
    data=run(rid,x_project)
    rows=[dict(case_id=r['case_id'],repetition=r['repetition'],status=r['status'],trace_id=r.get('trace_id'),
               evidence_url=f"/api/v1/runs/{rid}/traces/{r['trace_id']}" if r.get('trace_id') else None,
               metrics=[s['metric'] for s in r.get('scores',[]) if s.get('status') not in ('PASS','NA')])
          for r in data['results']]
    return dict(run_id=rid,version=data['spec']['target']['revision'],summary=data['summary'],
                details=f'/api/v1/runs/{rid}/report',observations=rows,release_approved=False)


@router.get('/runs/{rid}/traces/{trace_id}')
def trace_evidence(rid:str,trace_id:str,x_project:str=Header(default='default')):
    from apps.api.main import connection, run
    data=run(rid,x_project)
    row=next((r for r in data['results'] if r.get('trace_id')==trace_id),None)
    if row is None:
        raise HTTPException(404,'该运行中没有此追踪记录')
    with connection() as db:
        observations=db.execute("SELECT body FROM resources WHERE project=? AND kind='badcase-observation' AND json_extract(body,'$.run_id')=?",(x_project,rid))
        linked=[]
        for raw, in observations:
            obs=json.loads(raw)
            if any(e['trace_id']==trace_id for e in obs['evidence']):
                linked.append(obs['issue_id'])
    family=data['spec']['evaluator_version']
    domain='writing' if family.startswith('yanxu-') else 'data' if family.startswith('data-platform-') else None
    overlay=f'/api/v1/metric-registry/{domain}/v1/runs/{rid}/traces/{trace_id}/decisions' if domain else None
    return {'run_id':rid,'trace_id':trace_id,'sample':row,'issue_ids':linked,
            'hybrid_decisions_url':overlay,'decision_report':f'/api/v1/runs/{rid}/decision-report'}
