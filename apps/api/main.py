"""Local evaluation control plane. Run one worker process only."""
import hashlib
import json
import os
import re
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Literal, Annotated
from urllib.parse import urlparse

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ConfigDict, model_validator
from apps.api.audit import append as audit_append, read as audit_read
from apps.api.profiles import profile,default_database,dataset_allowed,target_allowed,run_allowed,bind_database

DB = os.getenv('EVAL_DB', str(default_database()))
app = FastAPI(title='衡尺评测 API', version='0.1.0')


@app.middleware('http')
async def service_access(request: Request, call_next):
    gateway_call=request.method=='POST' and re.fullmatch(r'/api/v1/tool-gateway/[0-9a-f-]{36}/calls',request.url.path)
    if request.url.path.startswith('/api/v1/') and request.url.path!='/api/v1/health' and not gateway_call:
        from apps.api.access import authorize
        status,detail=authorize(request.headers.get('authorization'),request.headers.get('x-project','default'),request.method not in ('GET','HEAD','OPTIONS'))
        if status!=200:
            return JSONResponse({'detail':detail},status_code=status,headers={'WWW-Authenticate':'Bearer'} if status==401 else {})
    return await call_next(request)


@contextmanager
def connection():
    db = sqlite3.connect(DB, timeout=15)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def init():
    with connection() as db:
        db.execute('PRAGMA journal_mode=WAL')
        from apps.api.migrations import migrate
        migrate(db)
        bind_database(db)


init()


class HandoffContract(BaseModel):
    model_config = ConfigDict(extra='forbid')
    from_agent: str = Field(min_length=1,max_length=100)
    to_agent: str = Field(min_length=1,max_length=100)
    required_fields: list[str] = Field(min_length=1,max_length=50)


class ProcessContract(BaseModel):
    model_config = ConfigDict(extra='forbid')
    version: Literal['workflow-process-v1'] = 'workflow-process-v1'
    required_actions: list[str] = Field(default_factory=list,max_length=50)
    max_calls: dict[str,Annotated[int,Field(strict=True,ge=0,le=1000)]] = Field(default_factory=dict,max_length=50)
    handoffs: list[HandoffContract] = Field(default_factory=list,max_length=50)

    @model_validator(mode='after')
    def validate_constraints(self):
        names=self.required_actions+list(self.max_calls)+[f for h in self.handoffs for f in [h.from_agent,h.to_agent,*h.required_fields]]
        if not names or any(not n.strip() or len(n)>100 for n in names):
            raise ValueError('过程约束须包含至少一项，名称必须为1到100个非空字符')
        if any(type(n) is not int or n<0 or n>1000 for n in self.max_calls.values()):
            raise ValueError('调用次数上限须为0到1000的整数')
        return self


class Case(BaseModel):
    id: str = Field(min_length=1, max_length=100)
    input: Any
    expected: Any
    forbidden_actions: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    checks: list[dict[str, Any]] = Field(default_factory=list, max_length=50)
    evaluation: Literal['exact', 'yanxu-writing-v1','yanxu-agent-v1','data-platform-v1','data-platform-v2','data-platform-http-v1'] = 'exact'
    process_contract: ProcessContract | None = None
    data_contract: dict[str,Any] | None = None

    @model_validator(mode='after')
    def validate_data_contract(self):
        if self.evaluation=='yanxu-agent-v1':
            from integrations.yanxu.agent_quality import validate_case as validate_quality
            from apps.api.agent_behavior import validate_case as validate_behavior
            validate_quality(self.model_dump())
            validate_behavior(self.model_dump())
        if self.evaluation=='data-platform-v2':
            from benchmarks.data_platform.scorer_v2 import validate_case
            validate_case(self.model_dump())
        elif self.evaluation=='data-platform-v1':
            from benchmarks.data_platform.scorer import validate_contract
            validate_contract(self.data_contract)
        elif self.data_contract is not None:
            raise ValueError('data_contract仅用于data-platform-v1评分')
        return self


class Dataset(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    cases: list[Case] = Field(min_length=1, max_length=500)
    snapshot: str = Field(min_length=1, max_length=200)


class Target(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    adapter: Literal['fixture', 'http', 'yanxu-agent-offline', 'yanxu-local', 'yanxu-workflow', 'yanxu-lifecycle', 'yanxu-boundaries', 'yanxu-knowledge', 'yanxu-browser','data-platform-local','datahub-http']
    mode: Literal['correct', 'regression', 'timeout'] = 'correct'
    url: str | None = None
    revision: str = Field(min_length=1, max_length=200)
    tool_gateway: bool = False


class Plan(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    dataset_id: str
    target_id: str
    repetitions: int = Field(default=1, ge=1, le=5)
    timeout_seconds: float = Field(default=5, ge=.1, le=60)
    max_calls: int = Field(default=100, ge=1, le=2500)


class PreparationRequest(BaseModel):
    suite: Literal['observed-workflow','agents','modules','workflow','lifecycle','boundaries','knowledge','browser','data','data-http','data-workbench','data-warehouse','data-quality','data-evidence','data-orchestration','data-followup','data-supervision']


@app.post('/api/v1/preparations',status_code=201)
def prepare_versions(data: PreparationRequest,x_project: str = Header(default='default')):
    from apps.api.preparations import prepare
    return prepare(data.suite,x_project)


@app.get('/api/v1/preparations')
def prepared_versions(suite: str,x_project: str = Header(default='default')):
    from apps.api.preparations import listing
    return listing(suite,x_project)


def resource(db, rid, project, kind):
    row = db.execute('SELECT * FROM resources WHERE id=? AND project=? AND kind=?', (rid,project,kind)).fetchone()
    if not row:
        raise HTTPException(404, '资源不存在或不属于当前项目')
    return dict(row) | {'body':json.loads(row['body'])}


def save_resource(kind, name, body, project):
    if len(json.dumps(body)) > 2_000_000:
        raise HTTPException(413,'资源超过 2MB 限制')
    rid = str(uuid.uuid4())
    with connection() as db:
        db.execute('INSERT INTO resources VALUES(?,?,?,?,?,?)',(rid,project,kind,name,json.dumps(body,ensure_ascii=False),time.time()))
        audit_append(db,project,kind+'.created',rid,{'kind':kind})
    return {'id':rid,'name':name,'body':body}


@app.get('/api/v1/health')
def health():
    return {'status':'ok','mode':'local-single-user','scorer':'rules-v1','service_profile':profile()}


@app.get('/api/v1/integrations/agent-stack')
def agent_stack_status():
    from apps.api.observability import stack_status
    return stack_status()


class MetricsComparisonInput(BaseModel):
    document: dict[str,Any]

    @model_validator(mode='after')
    def bound_records(self):
        if len(json.dumps(self.document,allow_nan=False))>1_000_000:raise ValueError('指标输入超过1MB')
        for name in ('baseline','candidate'):
            version=self.document.get(name)
            if not isinstance(version,dict) or not isinstance(version.get('records'),list) or len(version['records'])>5000:
                raise ValueError('每版本须提供不超过5000条记录')
        return self


def require_writing_metrics():
    if profile()=='data':raise HTTPException(404,'数据站点不提供写作指标')


@app.post('/api/v1/agentops/replay', status_code=201)
def agentops_replay(request_id: uuid.UUID | None = None, x_project: str = Header(default='default')):
    require_writing_metrics()
    from apps.api.agentops import replay
    body = replay(x_project, request_id or uuid.uuid4())
    if body is None:
        raise HTTPException(409, '已有离线回放正在执行')
    return save_resource('agentops', '写作失败离线回放', body, x_project)


@app.post('/api/v1/agentops/cancel/{request_id}')
def cancel_agentops(request_id: uuid.UUID, x_project: str = Header(default='default')):
    require_writing_metrics()
    from apps.api.agentops import cancel
    return {'requested': cancel(x_project, request_id)}


@app.get('/api/v1/agentops/plans')
def writing_plan_history(x_project: str = Header(default='default')):
    if profile() != 'writing' or x_project != 'default':
        return []
    from apps.api.agentops import verified_plans
    return verified_plans()


@app.get('/api/v1/agentops/subscription')
def subscription_history(x_project: str = Header(default='default')):
    if profile() != 'writing' or x_project != 'default':
        return []
    from apps.api.agentops import subscription_reports
    return subscription_reports()


@app.get('/api/v1/agentops/reports')
def agentops_reports(x_project: str = Header(default='default')):
    require_writing_metrics()
    with connection() as db:
        rows = db.execute("SELECT id FROM resources WHERE project=? AND kind='agentops' ORDER BY created DESC LIMIT 20", (x_project,))
        return [resource(db, row['id'], x_project, 'agentops') for row in rows]


from apps.api.paper_metrics import Manifest, Snapshot, reconcile
from apps.api import paper_inbox
from apps.api.chapter_grid import GridRequest, chapter_grid
from apps.api import prospective_chapters


@app.post('/api/v1/writing-metrics/prospective-chapters',status_code=201)
def freeze_prospective_chapters(data: prospective_chapters.Prospective, x_project: str=Header(default='default')):
    require_writing_metrics()
    if x_project != 'default':
        raise HTTPException(404,'写作收件库仅属于默认项目')
    try:
        mark = prospective_chapters.watermark(paper_inbox.INBOX)
    except sqlite3.Error as exc:
        raise HTTPException(503,'写作收件库不可用') from exc
    return save_resource('prospective-chapter-plan',data.run_id,dict(spec=data.model_dump(mode='json'),
                         plan_id=data.digest(),planned_coordinates=data.size(),inbox_watermark=mark),x_project)


@app.post('/api/v1/writing-metrics/prospective-chapters/{rid}/chapter-grid',status_code=201)
def resolve_prospective_chapters(rid: str,data: paper_inbox.AutoImportRequest,x_project: str=Header(default='default')):
    require_writing_metrics()
    if x_project != 'default':
        raise HTTPException(404,'写作收件库仅属于默认项目')
    with connection() as db:
        frozen = resource(db,rid,x_project,'prospective-chapter-plan')
    try:
        grid = prospective_chapters.resolve(frozen,data.as_of,paper_inbox.INBOX)
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from exc
    except sqlite3.Error as exc:
        raise HTTPException(503,'写作收件库不可用') from exc
    return save_resource('paper-grid',frozen['name'],grid,x_project)
from apps.api.chapter_review import ChapterReview, coordinate, review_id, review_summary


@app.post('/api/v1/writing-metrics/chapter-grids/{rid}/reviews',status_code=201)
def create_chapter_review(rid: str, data: ChapterReview, x_project: str = Header(default='default')):
    require_writing_metrics()
    with connection() as db:
        db.execute('BEGIN IMMEDIATE')
        grid=resource(db,rid,x_project,'paper-grid')['body']
        body=dict(data.model_dump(),grid_id=rid,evidence_mode=grid['evidence_mode'],
                  origin='caller_declaration',independently_verified=False,release_approved=False)
        if not any(coordinate(row)==coordinate(body) for row in grid['coordinates']):
            raise HTTPException(422,'章节坐标不属于此冻结计划')
        identifier=review_id(x_project,rid,body)
        old=db.execute('SELECT body FROM resources WHERE id=? AND project=? AND kind=?',
                       (identifier,x_project,'chapter-review')).fetchone()
        if old is not None:
            if json.loads(old['body']) != body:
                raise HTTPException(409,'此坐标已有不可变复核记录')
        else:
            db.execute('INSERT INTO resources VALUES(?,?,?,?,?,?)',
                       (identifier,x_project,'chapter-review',rid,json.dumps(body),time.time()))
            audit_append(db,x_project,'chapter-review.created',identifier,{'grid_id':rid})
        return resource(db,identifier,x_project,'chapter-review')


@app.get('/api/v1/writing-metrics/chapter-grids/{rid}/reviews')
def chapter_reviews(rid: str,x_project: str = Header(default='default')):
    require_writing_metrics()
    with connection() as db:
        grid=resource(db,rid,x_project,'paper-grid')['body']
        reviews=[json.loads(row['body']) for row in db.execute(
            'SELECT body FROM resources WHERE project=? AND kind=? AND name=? ORDER BY id',
            (x_project,'chapter-review',rid))]
        return dict(review_summary(grid,reviews),grid_id=rid)


@app.post('/api/v1/writing-metrics/manifests/{rid}/chapter-grid',status_code=201)
def paper_chapter_grid(rid: str, data: GridRequest, x_project: str = Header(default='default')):
    require_writing_metrics()
    if x_project!='default':
        raise HTTPException(404,'写作收件库仅属于默认项目')
    with connection() as db:
        manifest=Manifest.model_validate(resource(db,rid,x_project,'paper-manifest')['body'])
    try:
        result=chapter_grid(manifest,data,paper_inbox.INBOX)
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from exc
    except (OSError,sqlite3.Error) as exc:
        raise HTTPException(503,'写作收件库不可用') from exc
    return save_resource('paper-grid',manifest.run_id,dict(result,manifest_id=rid),x_project)


@app.get('/api/v1/writing-metrics/chapter-grids/{rid}')
def read_chapter_grid(rid: str,x_project: str = Header(default='default')):
    require_writing_metrics()
    with connection() as db:
        return resource(db,rid,x_project,'paper-grid')


@app.post('/api/v1/writing-metrics/manifests', status_code=201)
def freeze_paper_manifest(data: Manifest, x_project: str = Header(default='default')):
    require_writing_metrics()
    if len({task.task_id for task in data.tasks}) != len(data.tasks):
        raise HTTPException(422, '重复的任务编号')
    return save_resource('paper-manifest', data.run_id, data.model_dump(mode='json'), x_project)


@app.post('/api/v1/writing-metrics/manifests/{rid}/snapshots', status_code=201)
def record_paper_snapshot(rid: str, data: Snapshot, x_project: str = Header(default='default')):
    require_writing_metrics()
    with connection() as db:
        manifest = resource(db, rid, x_project, 'paper-manifest')
    try:
        summary = reconcile(Manifest.model_validate(manifest['body']), data)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    body = {'manifest_id': rid, 'snapshot': data.model_dump(mode='json'), 'summary': summary}
    return save_resource('paper-snapshot', summary['run_id'], body, x_project)


@app.get('/api/v1/writing-metrics/snapshots/{rid}')
def read_paper_snapshot(rid: str, x_project: str = Header(default='default')):
    require_writing_metrics()
    with connection() as db:
        return resource(db, rid, x_project, 'paper-snapshot')


@app.get('/api/v1/writing-metrics/snapshot-comparison')
def compare_paper_snapshots(baseline: str, candidate: str, x_project: str = Header(default='default')):
    require_writing_metrics()
    from apps.api.paper_comparison import compare
    documents = []
    with connection() as db:
        for rid in (baseline,candidate):
            body = resource(db,rid,x_project,'paper-snapshot')['body']
            manifest = resource(db,body['manifest_id'],x_project,'paper-manifest')['body']
            documents.append((manifest,body['snapshot']))
    try:
        comparison = compare(*documents)
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from exc
    return dict(comparison,baseline_snapshot_id=baseline,candidate_snapshot_id=candidate)


@app.get('/api/v1/writing-metrics/snapshots/{rid}/report.txt')
def export_paper_snapshot(rid: str, x_project: str = Header(default='default')):
    from apps.api.paper_snapshot_report import render_snapshot
    frozen = read_paper_snapshot(rid, x_project)
    return Response(render_snapshot(frozen), media_type='text/plain; charset=utf-8')


@app.post('/api/v1/writing-metrics/manifests/{rid}/inbox', status_code=201)
def import_paper_inbox(rid: str, data: paper_inbox.ImportRequest | paper_inbox.AutoImportRequest, x_project: str = Header(default='default')):
    require_writing_metrics()
    if x_project != 'default':
        raise HTTPException(404, '本地写作收件库仅属于默认项目')
    with connection() as db:
        manifest = Manifest.model_validate(resource(db, rid, x_project, 'paper-manifest')['body'])
    try:
        if isinstance(data, paper_inbox.AutoImportRequest):
            snapshot, sources = paper_inbox.automatic_snapshot(manifest, data.as_of, paper_inbox.INBOX)
        else:
            snapshot, sources = paper_inbox.read_attempts(data, manifest.version,
                'business' if manifest.evidence_mode == 'real' else 'controlled_offline', paper_inbox.INBOX)
        summary = reconcile(manifest, snapshot)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except (OSError, sqlite3.Error) as exc:
        raise HTTPException(503, '本地写作收件库不可用') from exc
    return save_resource('paper-snapshot', manifest.run_id,
        {'manifest_id':rid, 'snapshot':snapshot.model_dump(mode='json'), 'summary':summary, 'source_events':sources}, x_project)


@app.post('/api/v1/writing-metrics/reports',status_code=201)
def create_metrics_report(data: MetricsComparisonInput,x_project: str = Header(default='default')):
    require_writing_metrics()
    from scripts.run_writing_metrics import compare_versions
    try:body=compare_versions(data.document)
    except (ValueError,KeyError,TypeError,AttributeError,OverflowError) as exc:raise HTTPException(422,'指标记录无效或版本不可比较：'+str(exc)) from exc
    return save_resource('writing-metrics','写作指标版本比较',body,x_project)


@app.get('/api/v1/writing-metrics/reports')
def metrics_reports(x_project: str = Header(default='default')):
    require_writing_metrics()
    with connection() as db:
        return [resource(db,row['id'],x_project,'writing-metrics') for row in db.execute("SELECT id FROM resources WHERE project=? AND kind='writing-metrics' ORDER BY created DESC",(x_project,))]


@app.post('/api/v1/writing-metrics/diagnostic',status_code=201)
def metrics_diagnostic(x_project: str = Header(default='default')):
    require_writing_metrics()
    from scripts.run_writing_metrics import run_suite
    return create_metrics_report(MetricsComparisonInput(document={'baseline':run_suite('baseline'),'candidate':run_suite('candidate')}),x_project)


@app.get('/api/v1/writing-metrics/reports/{rid}')
def metrics_report(rid: str,x_project: str = Header(default='default')):
    require_writing_metrics()
    with connection() as db:return resource(db,rid,x_project,'writing-metrics')


@app.get('/api/v1/agent-roles')
def agent_roles():
    root=Path(__file__).resolve().parents[2]
    try:
        path=root/'agents/roles.v1.json'
        value=json.loads(path.read_text(encoding='utf-8'))
        if value['schema_version']!='evaluation-agent-roles-v1':raise ValueError('unknown role version')
        ids=set()
        for role in value['roles']:
            if role['id'] in ids:raise ValueError('duplicate role')
            ids.add(role['id'])
            source=(root/role['role_file']).resolve()
            if not source.is_relative_to(root):raise ValueError('role outside root')
            role['configured']=source.is_file()
        if profile()!='hub':
            service='AI写作助手' if profile()=='writing' else '数据中台'
            value['roles']=[role for role in value['roles'] if role['service'] in (service,'共享平台')]
        return {**value,'source_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'automatically_running':False}
    except (OSError,ValueError,KeyError,TypeError) as exc:raise HTTPException(503,'Agent职责配置不可用') from exc


@app.get('/api/v1/capabilities')
def capability_coverage(x_project: str = Header(default='default')):
    from apps.api.capabilities import inspect
    return inspect(x_project)


@app.post('/api/v1/datasets', status_code=201)
def dataset(data: Dataset, x_project: str = Header(default='default')):
    if not dataset_allowed(data.model_dump()):raise HTTPException(422,'此站点只接受所属业务的独立评测数据集')
    if len({c.id for c in data.cases}) != len(data.cases):
        raise HTTPException(422,'样本 ID 不能重复')
    return save_resource('dataset',data.name,data.model_dump(),x_project)


@app.post('/api/v1/targets', status_code=201)
def target(data: Target, x_project: str = Header(default='default')):
    return save_resource('target',data.name,target_body(data),x_project)


def target_body(data: Target):
    if not target_allowed(data.model_dump()):raise HTTPException(422,'此站点不接受另一业务的被测目标')
    if data.adapter == 'http':
        parsed = urlparse(data.url or '')
        allowed = os.getenv('EVAL_ALLOWED_HOSTS','').split(',')
        if parsed.scheme not in ('http','https') or not parsed.hostname or parsed.hostname not in allowed or parsed.username or parsed.password:
            raise HTTPException(422,'HTTP 目标须使用服务端 EVAL_ALLOWED_HOSTS 中的主机，不允许 URL 凭证')
    body=data.model_dump(exclude={'tool_gateway'})
    if data.adapter=='yanxu-agent-offline':
        if data.mode!='correct' or data.url is not None:
            raise HTTPException(422,'逐 Agent 离线目标仅运行明确标记的合成诊断')
        from integrations.yanxu.agent_adapter import get_manifest
        try:body['manifest']=get_manifest()
        except OSError as exc:raise HTTPException(503,'Agent 诊断源码或业务目录不可读取') from exc
    if data.tool_gateway:
        if data.adapter!='http':raise HTTPException(422,'工具网关仅支持显式接入的HTTP隔离目标')
        body['tool_gateway']=True
        body['gateway_origin']=gateway_origin()
    if data.adapter=='datahub-http':
        if data.mode!='correct' or data.url is not None:
            raise HTTPException(422,'原生 HTTP 仅使用内置隔离目标')
        try:
            from integrations.data_platform.http_adapter import EVIDENCE_REVISION,get_manifest
            body['manifest']=get_manifest(evidence=data.revision==EVIDENCE_REVISION)
        except (OSError,ValueError) as exc:
            raise HTTPException(503,'隔离 DataHub 源码不可用') from exc
    if data.adapter=='data-platform-local':
        if data.mode=='timeout':raise HTTPException(422,'数据模块仅支持真实离线计算或明确回归注入')
        try:
            from integrations.data_platform.adapter import get_manifest
            body['manifest']=get_manifest()
        except Exception as exc:raise HTTPException(503,'数据中台真实模块不可用：'+type(exc).__name__) from exc
    if data.adapter in ('yanxu-local','yanxu-workflow','yanxu-lifecycle','yanxu-boundaries','yanxu-knowledge','yanxu-browser'):
        if data.adapter!='yanxu-local' and data.mode!='correct': raise HTTPException(422,'工作流适配器仅支持真实离线编排')
        if data.mode=='timeout': raise HTTPException(422,'写作模块仅支持真实执行或明确标记的回归注入')
        try:
            if data.adapter=='yanxu-browser':
                from integrations.yanxu.browser_adapter import get_manifest
            elif data.adapter=='yanxu-knowledge':
                from integrations.yanxu.knowledge_adapter import get_manifest
            elif data.adapter=='yanxu-boundaries':
                from integrations.yanxu.boundaries_adapter import get_manifest
            elif data.adapter=='yanxu-lifecycle':
                from integrations.yanxu.lifecycle_adapter import get_manifest
            elif data.adapter=='yanxu-workflow':
                from integrations.yanxu.workflow_adapter import get_manifest
            else:
                from integrations.yanxu.adapter import get_manifest
            body['manifest']=get_manifest()
        except Exception as exc:
            raise HTTPException(503,f'写作模块版本不可用：{type(exc).__name__}') from exc
    return body


def gateway_origin():
    value=os.getenv('EVAL_GATEWAY_BASE_URL','http://127.0.0.1:8765').rstrip('/')
    url=urlparse(value)
    try:port_ok=url.port is None or 1<=url.port<=65535
    except ValueError:port_ok=False
    if not port_ok or url.scheme!='http' or url.hostname not in ('127.0.0.1','localhost') or url.username or url.password or url.path or url.query or url.fragment:
        raise HTTPException(422,'EVAL_GATEWAY_BASE_URL必须为本机HTTP源地址')
    return value


from apps.api.tool_gateway import ToolCall


@app.post('/api/v1/tool-gateway/{session_id}/calls')
def gateway_tool_call(session_id: str,data: ToolCall,authorization: str | None = Header(default=None)):
    from apps.api.tool_gateway import invoke
    with connection() as db:return invoke(db,session_id,authorization,data)


@app.get('/api/v1/tool-gateway/{session_id}')
def gateway_session(session_id: str,x_project: str = Header(default='default')):
    from apps.api.tool_gateway import read
    try:
        with connection() as db:return read(db,session_id,x_project)
    except ValueError as exc:raise HTTPException(409,'网关记录完整性校验失败') from exc


@app.get('/api/v1/templates/yanxu-writing')
def writing_template(suite: Literal['observed-workflow','agents','modules','workflow','lifecycle','boundaries','knowledge','browser']='modules'):
    if profile()=='data':raise HTTPException(404,'数据站点不提供写作用例')
    if suite=='observed-workflow':
        from integrations.yanxu.observed_template import template
        return Dataset.model_validate(template()).model_dump()
    if suite=='agents':
        from integrations.yanxu.agent_adapter import template
        return Dataset.model_validate(template()).model_dump()
    filename={'modules':'module-cases.v1.json','workflow':'workflow-cases.v1.json','lifecycle':'lifecycle-cases.v1.json','boundaries':'boundaries-cases.v1.json','knowledge':'knowledge-cases.v1.json','browser':'browser-cases.v1.json'}[suite]
    path=Path(__file__).resolve().parents[2]/'benchmarks'/'yanxu'/filename
    if not path.exists(): raise HTTPException(503,'写作模块用例尚未就绪')
    data=json.loads(path.read_text(encoding='utf-8-sig'))
    return Dataset.model_validate(data).model_dump()


@app.get('/api/v1/templates/data-platform')
def data_platform_template(version: Literal['v1','v2','http-v1','workbench-v1','warehouse-v1','quality-v1','evidence-v1','orchestration-v1','followup-v1','supervision-v1']='v1'):
    if profile()=='writing':raise HTTPException(404,'写作站点不提供数据中台用例')
    path=Path(__file__).resolve().parents[2]/('benchmarks/data_platform/cases.'+version+'.json')
    if not path.is_file():raise HTTPException(503,'数据中台评测模板尚未就绪')
    return Dataset.model_validate(json.loads(path.read_text(encoding='utf-8-sig'))).model_dump()


def evaluator_hash():
    root=Path(__file__).resolve().parents[2]
    digest=hashlib.sha256(b'evaluator-code-v2\0')
    # Include dispatch, aggregate rules and writing checks, not just scorer.py.
    for name in ('apps/api/worker.py','benchmarks/yanxu/scorer.py','apps/api/process_scorer.py','apps/api/tool_gateway.py','benchmarks/data_platform/scorer.py','benchmarks/data_platform/scorer_v2.py','integrations/yanxu/agent_quality.py','integrations/yanxu/agent_catalog.json','integrations/yanxu/agent_catalog.v2.json','apps/api/agent_behavior.py'):
        digest.update(name.encode()+b'\0'+(root/name).read_bytes()+b'\0')
    return digest.hexdigest()


@app.get('/api/v1/resources/{kind}')
def resources(kind: Literal['dataset','target'], x_project: str = Header(default='default')):
    with connection() as db:
        values=[dict(r) | {'body':json.loads(r['body'])} for r in db.execute('SELECT * FROM resources WHERE project=? AND kind=? ORDER BY created DESC',(x_project,kind))]
        return [r for r in values if (dataset_allowed if kind=='dataset' else target_allowed)(r['body'])]


@app.post('/api/v1/runs', status_code=201)
def create_run(plan: Plan, idempotency_key: str = Header(min_length=1,max_length=200), x_project: str = Header(default='default')):
    digest = hashlib.sha256(plan.model_dump_json().encode()).hexdigest()
    with connection() as db:
        db.execute('BEGIN IMMEDIATE')
        existing=db.execute('SELECT * FROM runs WHERE project=? AND idem=?',(x_project,idempotency_key)).fetchone()
        if existing:
            if not run_allowed(json.loads(existing['spec'])):raise HTTPException(409,'幂等键对应当前站点不可见实验')
            if existing['digest'] != digest:
                raise HTTPException(409,'幂等键已用于其他请求')
            return run_view(db,existing)
        ds=resource(db,plan.dataset_id,x_project,'dataset')
        tg=resource(db,plan.target_id,x_project,'target')
        if not dataset_allowed(ds['body']) or not target_allowed(tg['body']):raise HTTPException(422,'实验不能跨越写作/数据站点业务边界')
        if tg['body'].get('tool_gateway'):
            from apps.api.tool_gateway import TOOLS
            for case in ds['body']['cases']:
                contract=(case['input'].get('behavior_contract') if case.get('evaluation')=='yanxu-agent-v1' else case.get('process_contract')) or {}
                if (set(contract.get('required_actions',[]))|set(contract.get('max_calls',{})))-set(TOOLS):
                    raise HTTPException(422,'网关过程动作仅允许text.sha256和text.length；其他动作请单独评测')
        if len(ds['body']['cases'])*plan.repetitions > plan.max_calls:
            raise HTTPException(422,'样本数量乘重复次数超过调用预算')
        evaluations={c.get('evaluation','exact') for c in ds['body']['cases']}
        if 'yanxu-agent-v1' in evaluations:
            if len(evaluations)!=1 or tg['body']['adapter'] not in ('yanxu-agent-offline','http'):
                raise HTTPException(422,'逐 Agent 数据集必须独立，并使用离线诊断或隔离 HTTP 目标')
        elif tg['body']['adapter']=='yanxu-agent-offline':
            raise HTTPException(422,'逐 Agent 离线目标只能运行配套数据集')
        if ('data-platform-http-v1' in evaluations)!=(tg['body']['adapter']=='datahub-http'):
            raise HTTPException(422,'原生 HTTP 数据集与隔离目标必须配对')
        if any(v.startswith('data-platform-') for v in evaluations) and len(evaluations)!=1:
            raise HTTPException(422,'数据中台契约须使用独立数据集，不与其他评分版本混合')
        version=next(iter(evaluations)) if any(v.startswith('data-platform-') for v in evaluations) or 'yanxu-agent-v1' in evaluations else 'yanxu-writing-v1' if 'yanxu-writing-v1' in evaluations else 'rules-v1'
        spec=plan.model_dump() | {'dataset':ds['body'],'target':tg['body'],'evaluator_version':version}
        spec['evaluator_hash']=evaluator_hash()
        frozen_scorer = ds['body'].get('live_scorer')
        if frozen_scorer is not None and frozen_scorer != spec['evaluator_hash']:
            raise HTTPException(409, '在线失败样本的评分器已变化，请按新版本重新采样')
        try:
            capacity = int(os.getenv('EVAL_MAX_PENDING_RUNS', '128'))
            if capacity < 1:
                raise ValueError
        except ValueError:
            raise HTTPException(503, {'code':'QUEUE_CONFIG_INVALID','message':'评测队列容量配置无效'})
        pending = db.execute("SELECT count(*) FROM runs WHERE status IN ('QUEUED','RUNNING')").fetchone()[0]
        if pending >= capacity:
            raise HTTPException(503, {'code':'QUEUE_FULL','message':'评测队列已满','capacity':capacity},
                                headers={'Retry-After':'5'})
        rid=str(uuid.uuid4()); now=time.time()
        db.execute('INSERT INTO runs VALUES(?,?,?,?,?,?,?,?,?,?)',(rid,x_project,plan.name,json.dumps(spec,ensure_ascii=False),'QUEUED',now,now,idempotency_key,digest,None))
        audit_append(db,x_project,'run.created',rid,{'dataset_id':plan.dataset_id,'target_id':plan.target_id})
        return run_view(db,db.execute('SELECT * FROM runs WHERE id=?',(rid,)).fetchone())


def run_view(db, row):
    data=dict(row); data['spec']=json.loads(data['spec'])
    results=[json.loads(r[0]) for r in db.execute('SELECT body FROM results WHERE run_id=? ORDER BY rowid',(row['id'],))]
    reviews=[dict(r) for r in db.execute('SELECT * FROM reviews WHERE run_id=? ORDER BY created',(row['id'],))]
    for review in reviews:
        rubric=db.execute('SELECT rubric_version,body FROM review_rubrics WHERE review_id=?',(review['id'],)).fetchone()
        review['rubric_version']=rubric[0] if rubric else None
        review['rubric']=json.loads(rubric[1]) if rubric else []
    for result in results:
        result['original_status']=result['status']
        matching=[r for r in reviews if r['case_id']==result['case_id'] and r['repetition']==result['repetition']]
        result['reviews']=matching
        if result['status']=='NEEDS_REVIEW' and matching:
            result['status']=matching[-1]['decision']
    total=len(data['spec']['dataset']['cases'])*data['spec']['repetitions']
    passed=sum(r['status']=='PASS' for r in results)
    data['results']=results
    needs_review=sum(r['status']=='NEEDS_REVIEW' for r in results)
    failed=sum(r['status'] in ('FAIL','ERROR') for r in results)
    gate='INCOMPLETE'
    from apps.api.coverage import complete
    covered=complete(data['spec'],results)
    if data['status']=='COMPLETED' and covered:
        gate='FAIL' if failed else ('NEEDS_REVIEW' if needs_review else ('PASS' if passed==total else 'INCOMPLETE'))
    data['summary']={'total':total,'completed':len(results),'passed':passed,'pass_rate':passed/total if total else 0,'needs_review':needs_review,'failed':failed,'gate':gate,'coverage_complete':covered}
    return data


class RubricScore(BaseModel):
    model_config=ConfigDict(extra='forbid')
    dimension: Literal['grounding','completeness','instruction_following','expression']
    score: int = Field(strict=True,ge=1,le=5)
    reason: str = Field(min_length=5,max_length=1000)


class Review(BaseModel):
    case_id: str
    repetition: int = Field(ge=0)
    decision: Literal['PASS','FAIL']
    reason: str = Field(min_length=5,max_length=2000)
    rubric: list[RubricScore] = Field(default_factory=list,max_length=4)

    @model_validator(mode='after')
    def validate_rubric(self):
        if self.rubric:
            if len(self.rubric)!=4 or len({item.dimension for item in self.rubric})!=4:raise ValueError('分维度复核必须完整填写四个不同维度')
            if any(len(item.reason.strip())<5 for item in self.rubric):raise ValueError('每维须填写至少五字依据')
            if self.decision=='PASS' and any(item.score<3 for item in self.rubric):raise ValueError('复核通过时各维度至少3分')
        return self


@app.post('/api/v1/runs/{rid}/reviews', status_code=201)
def review(rid: str, data: Review, x_project: str = Header(default='default')):
    if len(data.reason.strip())<5: raise HTTPException(422,'复核依据至少需要五个非空白字符')
    with connection() as db:
        row=db.execute('SELECT * FROM runs WHERE id=? AND project=?',(rid,x_project)).fetchone()
        if not row or not run_allowed(json.loads(row['spec'])): raise HTTPException(404,'运行不存在')
        if row['status']!='COMPLETED': raise HTTPException(409,'请等待实验完成后复核')
        result=db.execute('SELECT body FROM results WHERE run_id=? AND case_id=? AND repetition=?',(rid,data.case_id,data.repetition)).fetchone()
        if not result: raise HTTPException(404,'样本结果不存在')
        if json.loads(result[0])['status']!='NEEDS_REVIEW': raise HTTPException(409,'仅人工待复核样本可人工裁决；不能覆盖确定性失败')
        if data.rubric and json.loads(row['spec'])['evaluator_version']!='yanxu-writing-v1':raise HTTPException(422,'写作维度评分只用于写作评测')
        review_id=str(uuid.uuid4())
        db.execute('INSERT INTO reviews VALUES(?,?,?,?,?,?,?)',(review_id,rid,data.case_id,data.repetition,data.decision,data.reason.strip(),time.time()))
        if data.rubric:db.execute('INSERT INTO review_rubrics VALUES(?,?,?)',(review_id,'writing-human-rubric-v1',json.dumps([item.model_dump() for item in data.rubric],ensure_ascii=False)))
        audit_append(db,x_project,'review.created',rid,{'case_id':data.case_id,'repetition':data.repetition,'decision':data.decision})
    return run(rid,x_project)


@app.post('/api/v1/runs/{rid}/regression-dataset', status_code=201)
def regression_dataset(rid: str, x_project: str = Header(default='default')):
    from apps.api.regression_flow import intake
    data=run(rid,x_project)
    with connection() as db:
        db.execute('BEGIN IMMEDIATE')
        return intake(db,x_project,data)


@app.get('/api/v1/runs/{rid}/report')
def report(rid: str, x_project: str = Header(default='default')):
    data=run(rid,x_project)
    from apps.api.agent_feedback import build_feedback
    return {'schema_version':'evaluation-report-v1','exported_at':time.time(),'run':data,
            'agent_feedback':build_feedback(data) if data['spec']['evaluator_version'] in ('yanxu-writing-v1','yanxu-agent-v1') else None,
            'limits':['本地单用户；复核为本地操作记录，不是已认证签名','离线模块评测不代表真实模型端到端质量']}


@app.get('/api/v1/runs/{rid}/agent-feedback')
def agent_feedback(rid: str, x_project: str = Header(default='default')):
    from apps.api.agent_feedback import build_feedback
    return build_feedback(run(rid, x_project))


@app.get('/api/v1/writing-agent-coverage')
def writing_agent_coverage(x_project: str = Header(default='default')):
    if profile()=='data':raise HTTPException(404,'数据站点不提供写作 Agent 覆盖')
    from apps.api.writing_agent_coverage import inspect
    return inspect(runs(x_project),evaluator_hash())


@app.get('/api/v1/agent-optimization')
def agent_optimization(baseline: str, candidate: str, x_project: str = Header(default='default')):
    from apps.api.agent_optimization import compare_optimization
    return compare_optimization(run(baseline,x_project),run(candidate,x_project))


@app.get('/api/v1/runs')
def runs(x_project: str = Header(default='default')):
    with connection() as db:
        return [run_view(db,r) for r in db.execute('SELECT * FROM runs WHERE project=? ORDER BY created DESC',(x_project,)) if run_allowed(json.loads(r['spec']))]


@app.get('/api/v1/runs/{rid}')
def run(rid: str, x_project: str = Header(default='default')):
    with connection() as db:
        row=db.execute('SELECT * FROM runs WHERE id=? AND project=?',(rid,x_project)).fetchone()
        if not row or not run_allowed(json.loads(row['spec'])): raise HTTPException(404,'运行不存在')
        return run_view(db,row)


@app.post('/api/v1/runs/{rid}/cancel')
def cancel(rid: str, x_project: str = Header(default='default')):
    with connection() as db:
        row=db.execute('SELECT * FROM runs WHERE id=? AND project=?',(rid,x_project)).fetchone()
        if not row or not run_allowed(json.loads(row['spec'])): raise HTTPException(404,'运行不存在')
        if row['status'] in ('QUEUED','RUNNING'):
            db.execute("UPDATE runs SET status='CANCELLED',updated=? WHERE id=?",(time.time(),rid))
            audit_append(db,x_project,'run.cancelled',rid)
    return run(rid,x_project)


@app.get('/api/v1/comparisons')
def compare(baseline: str, candidate: str, x_project: str = Header(default='default')):
    a=run(baseline,x_project); b=run(candidate,x_project)
    if a['status']!='COMPLETED' or b['status']!='COMPLETED': raise HTTPException(409,'只支持完整实验对比')
    if any(a['spec'].get(k)!=b['spec'].get(k) for k in ('dataset_id','repetitions','evaluator_version','evaluator_hash')):
        raise HTTPException(422,'对比需要相同数据集版本、重复次数和评分器版本')
    if not a['summary']['coverage_complete'] or not b['summary']['coverage_complete']:raise HTTPException(409,'实验结果覆盖不完整，不能比较')
    index={(r['case_id'],r['repetition']):r for r in a['results']}
    changes=[]
    for r in b['results']:
        old=index[(r['case_id'],r['repetition'])]
        changes.append({'case_id':r['case_id'],'repetition':r['repetition'],'before':old['status'],'after':r['status'],'latency_delta_ms':r['latency_ms']-old['latency_ms']})
    return {'baseline':a['name'],'candidate':b['name'],'pass_rate_delta':b['summary']['pass_rate']-a['summary']['pass_rate'],
            'new_failures':sum(c['before'] not in ('FAIL','ERROR') and c['after'] in ('FAIL','ERROR') for c in changes),
            'resolved_failures':sum(c['before'] in ('FAIL','ERROR') and c['after']=='PASS' for c in changes),
            'baseline_summary':a['summary'],'candidate_summary':b['summary'],'changes':changes}


@app.get('/api/v1/audit')
def audit(limit: int = 100, x_project: str = Header(default='default')):
    if not 1<=limit<=200:raise HTTPException(422,'limit须为1到200')
    with connection() as db:return audit_read(db,x_project,limit)


@app.post('/api/v1/runs/{rid}/archive',status_code=201)
def archive_report(rid: str,x_project: str = Header(default='default')):
    from apps.api.artifacts import put,ArtifactIntegrityError
    document=report(rid,x_project)
    try:
        metadata=put(x_project,json.dumps(document,ensure_ascii=False,sort_keys=True).encode('utf-8'),'application/json')
    except ArtifactIntegrityError as exc:raise HTTPException(409,'产物库完整性校验失败') from exc
    except ValueError as exc:raise HTTPException(422,'报告超过本地产物大小限制') from exc
    with connection() as db:audit_append(db,x_project,'report.archived',metadata['id'],{'run_id':rid,'sha256':metadata['sha256']})
    return metadata


@app.get('/api/v1/artifacts/{artifact_id}')
def download_artifact(artifact_id: str,x_project: str = Header(default='default')):
    from apps.api.artifacts import get,ArtifactIntegrityError
    try:metadata,content=get(x_project,artifact_id)
    except FileNotFoundError as exc:raise HTTPException(404,'产物不存在') from exc
    except ArtifactIntegrityError as exc:raise HTTPException(409,'产物完整性校验失败') from exc
    except ValueError as exc:raise HTTPException(422,'产物标识无效') from exc
    return Response(content,media_type=metadata['mime'],headers={'Content-Disposition':f'attachment; filename="artifact-{artifact_id}"','X-Content-Type-Options':'nosniff','Cache-Control':'no-store','X-Artifact-SHA256':metadata['sha256']})


from apps.api.regression_flow import router as regression_router
from apps.api.metric_registry import router as metric_registry_router
app.include_router(regression_router)
app.include_router(metric_registry_router)

dist=Path(__file__).resolve().parents[1]/'web'/('dist' if profile()=='hub' else 'dist-'+profile())
from apps.api.phone_trace import install as install_phone_trace
install_phone_trace(app, connection, audit_append, profile)
from apps.api.live_samples import router as live_router
app.include_router(live_router)
from apps.api.agentops_queue_api import register as register_queue
register_queue(app)
if dist.exists(): app.mount('/',StaticFiles(directory=dist,html=True),name='web')
