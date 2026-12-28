"""Atomic immutable dataset/target bundles; never pair independently selected versions."""
import json
import time
import uuid
from fastapi import HTTPException
from apps.api.audit import append as audit_append
from apps.api.profiles import profile

ADAPTERS={'modules':'yanxu-local','workflow':'yanxu-workflow','lifecycle':'yanxu-lifecycle','boundaries':'yanxu-boundaries','knowledge':'yanxu-knowledge','browser':'yanxu-browser','data':'data-platform-local'}


ADAPTERS['data-http']='datahub-http'
ADAPTERS['agents']='yanxu-agent-offline'
ADAPTERS['observed-workflow']='yanxu-workflow'
ADAPTERS['data-workbench']='datahub-http'
ADAPTERS['data-warehouse']='datahub-http'
ADAPTERS['data-quality']='datahub-http'
ADAPTERS['data-evidence']='datahub-http'
ADAPTERS['data-orchestration']='datahub-http'
ADAPTERS['data-followup']='datahub-http'
ADAPTERS['data-supervision']='datahub-http'
DATA_VERSIONS={'data':'v2','data-http':'http-v1','data-workbench':'workbench-v1','data-warehouse':'warehouse-v1','data-quality':'quality-v1','data-evidence':'evidence-v1','data-orchestration':'orchestration-v1','data-followup':'followup-v1','data-supervision':'supervision-v1'}


def allowed(suite):return profile()=='hub' or (suite in DATA_VERSIONS)==(profile()=='data')


def prepare(suite,project):
    from apps.api.main import connection,writing_template,data_platform_template,Target,target_body
    if suite not in ADAPTERS or not allowed(suite):raise HTTPException(404,'当前站点无此准备范围')
    data_version=DATA_VERSIONS.get(suite)
    dataset=data_platform_template(data_version) if data_version else writing_template(suite)
    modes=['correct','regression'] if suite in ('modules','data') else ['correct']
    revision='prepared-offline-v1'
    if suite=='data-evidence':
        from integrations.data_platform.http_adapter import EVIDENCE_REVISION
        revision=EVIDENCE_REVISION
    bodies=[target_body(Target(name=suite+' · '+mode,adapter=ADAPTERS[suite],mode=mode,revision=revision)) for mode in modes]
    if any(body.get('manifest')!=bodies[0].get('manifest') for body in bodies):raise HTTPException(409,'准备期间业务源码变化，请重新准备')
    now=time.time();identifier=str(uuid.uuid4())
    with connection() as db:
        db.execute('BEGIN IMMEDIATE')
        def resource(kind,name,body):
            rid=str(uuid.uuid4())
            db.execute('INSERT INTO resources VALUES(?,?,?,?,?,?)',(rid,project,kind,name,json.dumps(body,ensure_ascii=False),now))
            audit_append(db,project,kind+'.created',rid,{'preparation_id':identifier})
            return rid
        dataset_id=resource('dataset',dataset['name'],dataset)
        targets=[resource('target',body['name'],body) for body in bodies]
        db.execute('INSERT INTO preparations VALUES(?,?,?,?,?,?,?)',(identifier,project,suite,dataset_id,targets[0],targets[1] if len(targets)>1 else None,now))
        audit_append(db,project,'preparation.created',identifier,{'suite':suite,'dataset_id':dataset_id})
    return {'id':identifier,'suite':suite,'dataset_id':dataset_id,'baseline_target_id':targets[0],
            'regression_target_id':targets[1] if len(targets)>1 else None,'created':now,'case_count':len(dataset['cases'])}


def listing(suite,project):
    from apps.api.main import connection
    if suite not in ADAPTERS or not allowed(suite):raise HTTPException(404,'当前站点无此准备范围')
    with connection() as db:
        output=[]
        for row in db.execute('SELECT p.*,r.body FROM preparations p JOIN resources r ON r.id=p.dataset_id WHERE p.project=? AND p.suite=? ORDER BY p.created DESC',(project,suite)):
            value=dict(row);body=json.loads(value.pop('body'));output.append(value|{'case_count':len(body['cases'])})
        return output
