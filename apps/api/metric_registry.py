"""Versioned metric definitions and dry-run judge routing for each local site."""
import hashlib
import json
from typing import Annotated, Literal

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

from apps.api.profiles import profile

router = APIRouter(prefix='/api/v1/metric-registry')
VERSION = 'v1'
Domain = Literal['writing','data']
Digest = Annotated[str,Field(pattern='^[0-9a-f]{64}$')]


def metric(key, operation, population, evidence, unit='ratio', direction='higher', scorer='rule'):
    return dict(key=key, operation=operation, denominator=population, required_evidence=evidence.split(),
                unit=unit, direction=direction, scorer=scorer, missing='UNKNOWN',
                empty_population='NOT_APPLICABLE')


SHARED = [
    metric('completion_rate','到期并按时验收通过数 / 到期任务数','冻结清单中的到期应交任务','manifest acceptance'),
    metric('tool_success_rate','正常返回且结果满足格式的尝试数 / 全部发起尝试数','工具调用尝试，按尝试编号去重','attempts schema_validation'),
    metric('tool_accuracy','工具选择、参数和结果均正确的尝试数 / 应判尝试数','有冻结判定标准的工具尝试','attempts reference'),
    metric('input_tokens','汇总输入 Token','已观测且有输入用量的模型调用，另报全部尝试数','usage attempts','token','observe'),
    metric('output_tokens','汇总输出 Token','已观测且有输出用量的模型调用，另报全部尝试数','usage attempts','token','observe'),
    metric('p95_latency_ms','终态时间减受理时间的最近秩第95百分位','终态任务，另报未终态数','timestamps manifest','ms','lower'),
    metric('token_cost_per_task','各次调用按价格版本结算的总额 / 任务数','费用可对账的任务','price usage attempts','CNY/task','lower'),
    metric('exception_rate','发生异常的到期任务数 / 到期任务数','受理且已到期的任务','manifest outcomes',direction='lower'),
]
WRITING = [
    metric('recall_at_k','对每个查询计算前 K 命中相关文献占比，再平均','有完整标注且至少一篇相关文献的查询','ranking qrels cutoff'),
    metric('mrr','首个相关结果排名倒数的均值，未返回相关文献计零','具备完整相关性标注的适用查询','ranking qrels'),
    metric('ndcg_at_k','前 K 折损增益除以理想增益，再按查询平均','理想增益大于零的查询','ranking qrels cutoff'),
    metric('answer_accuracy','已核验正确主张数 / 应核验主张数','冻结原子主张清单','claims reference'),
    metric('citation_support','引文语义支持主张的项数 / 应判引用数','引文与原子主张配对','claims source_pages','ratio','higher','hybrid'),
    metric('argument_quality','按论证完整性量表打分后平均','有全文与研究要求的章节','chapter research_question','score_0_to_2','higher','hybrid'),
    metric('revision_closure','复核关闭的问题数 / 应关闭问题数','带稳定编号的本轮问题单','issues revised_text','ratio','higher','hybrid'),
    metric('adoption_rate','实际采纳结果数 / 已展示可决策结果数','获展示的写作结果','exposure adoption'),
    metric('time_saving_rate','同任务人工耗时差 / 原人工耗时','基准人工耗时大于零的配对任务','matched_times'),
]
DATA = [
    metric('schema_pass_rate','字段及类型符合契约的行数 / 检查行数','冻结结果集所有行','resultset schema'),
    metric('key_uniqueness','唯一且非空键的行数 / 应有键的行数','结果集需要主键的行','resultset keys'),
    metric('amount_accuracy','期间单位一致且金额在容差内的项数 / 应核对项数','冻结的指标期间与单位组合','resultset reference tolerance'),
    metric('source_coverage','来源可回溯且属于允许清单的记录数 / 需标注来源的记录数','要求来源的记录','resultset lineage allowlist'),
    metric('reconciliation_rate','满足冻结对账关系的项数 / 应核对项数','冻结对账关系','balances reference tolerance'),
    metric('explanation_quality','按结论与数据依据一致性量表取平均','有证据链的分析结论','analysis lineage reference','score_0_to_2','higher','hybrid'),
]
RUBRICS = {
    'citation_support':['原页矛盾或无支持','仅支持部分主张','原页支持完整主张'],
    'argument_quality':['缺少研究问题或论据','问题明确但关键推理缺证','问题、依据和结论连贯可核查'],
    'revision_closure':['问题仍存在','已改动但尚有未满足要求','原问题全部关闭且复核有据'],
    'explanation_quality':['结论与源数据冲突','部分结论有来源','每项结论均可回溯并与数值一致'],
}
POLICY = dict(version='hybrid-routing-v1',minimum_paired_labels=30,minimum_agreement=.9,
              calibration_scope='相同数据集、指标、量表和评分器的独立盲标',
              failed_calibration='human',missing_evidence='abstain',
              ratio_positive_anchor=2,model_results='provisional',release_approved=False)


def catalog(domain):
    metrics=SHARED+(WRITING if domain=='writing' else DATA)
    body=dict(version=VERSION, domain=domain, metrics=metrics, hybrid_policy=POLICY,
              rubrics={m['key']:RUBRICS[m['key']] for m in metrics if m['scorer']=='hybrid'})
    raw=json.dumps(body,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()
    return dict(body,sha256=hashlib.sha256(raw).hexdigest())


class Calibration(BaseModel):
    model_config=ConfigDict(extra='forbid')
    dataset_sha256: Digest
    evaluator_sha256: Digest
    registry_sha256: Digest
    metric: str
    evidence_sha256: Digest
    paired: Annotated[int,Field(strict=True,ge=0)]
    agreed: Annotated[int,Field(strict=True,ge=0)]
    independent: StrictBool

    @model_validator(mode='after')
    def valid_counts(self):
        if self.agreed>self.paired:
            raise ValueError('agreement exceeds paired sample count')
        return self


class RouteRequest(BaseModel):
    model_config=ConfigDict(extra='forbid')
    metric: str
    evidence: dict[str,Digest]
    dataset_sha256: Digest
    evaluator_sha256: Digest
    model_enabled: StrictBool=False
    disputed: StrictBool=False
    calibration: Calibration | None=None


def get_catalog(domain,version):
    if version!=VERSION or profile() not in ('hub',domain):
        raise HTTPException(404,'指标目录不存在')
    return catalog(domain)


@router.get('/{domain}/{version}')
def definitions(domain:Domain,version:str):
    return get_catalog(domain,version)


@router.post('/{domain}/{version}/route')
def route(domain:Domain,version:str,data:RouteRequest):
    registry=get_catalog(domain,version)
    spec=next((m for m in registry['metrics'] if m['key']==data.metric),None)
    if spec is None:
        raise HTTPException(404,'未知指标')
    missing=sorted(set(spec['required_evidence'])-data.evidence.keys())
    selected,reason='rule','deterministic_metric'
    if missing:
        selected,reason='abstain','required_evidence_missing'
    elif data.disputed:
        selected,reason='human','disputed_evidence'
    elif spec['scorer']=='hybrid':
        cal=data.calibration
        calibrated=(cal and cal.independent and cal.dataset_sha256==data.dataset_sha256
                    and cal.evaluator_sha256==data.evaluator_sha256 and cal.metric==data.metric
                    and cal.registry_sha256==registry['sha256'] and cal.paired>=POLICY['minimum_paired_labels']
                    and cal.agreed/cal.paired>=POLICY['minimum_agreement'])
        selected,reason=('model','provisional_judge') if calibrated and data.model_enabled else ('human','calibration_or_model_unavailable')
    return dict(route=selected,reason=reason,metric=data.metric,registry_sha256=registry['sha256'],
                policy_version=POLICY['version'],missing=missing,score=None,model_calls=0,
                calibration_source='caller_declaration' if data.calibration else None,release_approved=False)


class BoundResult(BaseModel):
    model_config=ConfigDict(extra='forbid')
    metric: str
    registry_sha256: Digest
    dataset_sha256: Digest
    evaluator_sha256: Digest
    artifact_sha256: Digest
    receipt_sha256: Digest
    cited_sha256: list[Digest]=Field(min_length=1,max_length=100)


class RuleResult(BoundResult):
    result: Literal['pass','redline','error']


class JudgeResult(BoundResult):
    status: Literal['scored','refused','error']
    anchor: Annotated[int,Field(strict=True,ge=0,le=2)] | None=None

    @model_validator(mode='after')
    def structured_result(self):
        if (self.status=='scored') != (self.anchor is not None):
            raise ValueError('only scored judge receipts carry an anchor')
        return self


class DecisionRequest(RouteRequest):
    artifact_sha256: Digest
    rule: RuleResult
    judge: JudgeResult | None=None


@router.post('/{domain}/{version}/decision')
def hybrid_decision(domain:Domain,version:str,data:DecisionRequest):
    registry=get_catalog(domain,version)
    routing=route(domain,version,data)
    definition=next(m for m in registry['metrics'] if m['key']==data.metric)
    if definition['scorer']!='hybrid':
        raise HTTPException(422,'此指标未定义混合评分量表')
    bind=(data.metric,registry['sha256'],data.dataset_sha256,data.evaluator_sha256,data.artifact_sha256)
    supplied=set(data.evidence.values())
    for receipt in (data.rule,data.judge):
        if receipt is None:
            continue
        scope=(receipt.metric,receipt.registry_sha256,receipt.dataset_sha256,receipt.evaluator_sha256,receipt.artifact_sha256)
        if scope!=bind or not set(receipt.cited_sha256).issubset(supplied):
            raise HTTPException(422,'评分回执版本或引用与本次证据不匹配')
    state,reason='human','independent_calibration_or_judge_required'
    score=None
    if data.rule.result=='redline':
        state,reason='veto','declared_deterministic_redline'
    elif routing['route']=='abstain':
        state,reason='abstain','required_evidence_missing'
    elif data.rule.result=='error':
        reason='rule_evaluator_error'
    elif data.judge and data.judge.status!='scored':
        reason='judge_'+data.judge.status
    elif routing['route']=='model' and data.judge:
        cited=set(data.judge.cited_sha256)
        required={data.evidence[key] for key in definition['required_evidence']}
        if not required.issubset(cited):
            reason='judge_citations_incomplete'
        else:
            state,reason='provisional','external_receipt_calibrated_by_declaration'
            score=data.judge.anchor
    return dict(state=state,reason=reason,anchor=score,metric=data.metric,registry_sha256=registry['sha256'],
                policy_version=POLICY['version'],rule_receipt=data.rule.receipt_sha256,
                judge_receipt=data.judge.receipt_sha256 if data.judge else None,
                independently_verified=False,model_calls=0,release_approved=False)


def canonical_sha(value):
    raw=json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()
    return hashlib.sha256(raw).hexdigest()


def trace_binding(db,project,run_id,trace_id,domain):
    row=db.execute('SELECT spec FROM runs WHERE id=? AND project=?',(run_id,project)).fetchone()
    if not row:
        raise HTTPException(404,'实验不存在')
    spec=json.loads(row['spec'])
    matches=db.execute("SELECT body FROM results WHERE run_id=? AND json_extract(body,'$.trace_id')=?",
                       (run_id,trace_id)).fetchall()
    if len(matches)!=1:
        raise HTTPException(404,'实验中没有唯一匹配的轨迹')
    result=json.loads(matches[0]['body'])
    case=next((item for item in spec['dataset']['cases'] if item['id']==result['case_id']),None)
    if not case:
        raise HTTPException(409,'冻结数据集中缺少样本')
    family=case.get('evaluation','')
    if not family.startswith('yanxu-' if domain=='writing' else 'data-platform-'):
        raise HTTPException(404,'当前领域未登记此类实验')
    return dict(run_id=run_id,trace_id=trace_id,case_id=result['case_id'],repetition=result['repetition'],
                original_status=result['status'],has_output=result.get('output') is not None,
                dataset_sha256=canonical_sha(spec['dataset']),artifact_sha256=canonical_sha(result.get('output')),
                evaluator_sha256=spec['evaluator_hash'])


OVERLAY='/{domain}/{version}/runs/{run_id}/traces/{trace_id}/decisions'


@router.get(OVERLAY)
def trace_decisions(domain:Domain,version:str,run_id:str,trace_id:str,x_project:str=Header(default='default')):
    from apps.api.main import connection
    registry=get_catalog(domain,version)
    with connection() as db:
        binding=trace_binding(db,x_project,run_id,trace_id,domain)
        key=canonical_sha([domain,version,run_id,trace_id])
        overlays=[json.loads(row['body']) for row in db.execute(
            'SELECT body FROM resources WHERE project=? AND kind=? AND name=? ORDER BY id',(x_project,'hybrid-overlay',key))]
    return dict(binding=binding,registry_sha256=registry['sha256'],overlays=overlays,release_approved=False)


@router.post(OVERLAY,status_code=201)
def record_trace_decision(domain:Domain,version:str,run_id:str,trace_id:str,data:DecisionRequest,
                          x_project:str=Header(default='default')):
    from apps.api.main import connection
    from apps.api.audit import append
    import time
    decision=hybrid_decision(domain,version,data)
    with connection() as db:
        db.execute('BEGIN IMMEDIATE')
        binding=trace_binding(db,x_project,run_id,trace_id,domain)
        if not binding['has_output'] or any(binding[k]!=getattr(data,k) for k in ('dataset_sha256','artifact_sha256','evaluator_sha256')):
            raise HTTPException(422,'冻结数据集、评分器或轨迹产物不匹配')
        group=canonical_sha([domain,version,run_id,trace_id])
        identifier=canonical_sha([x_project,group,data.metric])
        body=dict(id=identifier,binding=binding,request=data.model_dump(mode='json'),decision=decision)
        existing=db.execute('SELECT body FROM resources WHERE id=?',(identifier,)).fetchone()
        if existing:
            if json.loads(existing['body'])!=body:
                raise HTTPException(409,'此轨迹与指标已存在不可变评分记录')
        else:
            db.execute('INSERT INTO resources VALUES(?,?,?,?,?,?)',
                       (identifier,x_project,'hybrid-overlay',group,json.dumps(body),time.time()))
            append(db,x_project,'hybrid-overlay.created',identifier,{'run_id':run_id,'trace_id':trace_id})
    return body
