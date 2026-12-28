"""Derive proposed improvements from frozen receipts, without model calls or labels."""
import argparse
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
TASKS = {'readiness','topic','references','proposal','draft','outline','reading','advisor',
         'rewrite','defense','dataset','revise','integrity','expression','quality-center','database','empirical'}


def analyze(report):
    calls = report['provider_calls']
    if report.get('mode') != 'business' or type(report.get('sent')) is not int or report['sent'] != len(calls):
        raise ValueError('Only complete reported provider receipts are supported')
    hashes = [c.get('request_sha256') for c in calls]
    if len(set(hashes)) != len(hashes) or any(not isinstance(h,str) or not re.fullmatch('[0-9a-f]{64}',h) for h in hashes):
        raise ValueError('Missing or repeated provider receipts')
    totals = {k:0 for k in ('input','output','cache','reasoning','total')}
    for call in calls:
        usage = call.get('usage')
        if usage is None:usage={}
        if not isinstance(usage,dict):raise ValueError('Malformed usage receipt')
        for key in totals:
            value = usage.get(key)
            if value is not None and (type(value) is not int or value < 0):
                raise ValueError('Invalid usage count')
            totals[key] = None if value is None or totals[key] is None else totals[key]+value
        for child,parent in (('cache','input'),('reasoning','output')):
            if usage.get(child) is not None and usage.get(parent) is not None and usage[child]>usage[parent]:
                raise ValueError('Usage subset exceeds parent')
        if all(usage.get(k) is not None for k in ('input','output','total')) and usage['total']!=usage['input']+usage['output']:
            raise ValueError('Inconsistent token total')
    peak = None if totals['input'] is None or totals['output'] is None else str(
        (Decimal(totals['input'])*2+Decimal(totals['output'])*8)/Decimal(1000000))
    if peak is not None:peak=format(Decimal(peak),'.6f')
    rows=[]
    seen=set()
    for stage in report['stages']:
        task=stage['stage']
        if task not in TASKS or task in seen:raise ValueError('Unknown or repeated stage')
        seen.add(task)
        paid=[c for c in calls if c['stage']==task]
        blocked=any(a.get('status')=='BLOCKED' for a in stage.get('attempts',[]))
        if blocked:state='PARTIAL_POLICY_BLOCK' if paid else 'POLICY_BLOCK'
        elif stage['status']=='BUSINESS_PRECONDITION_OR_CAPABILITY':state='BUSINESS_PRECONDITION'
        elif stage['status']=='EXECUTED_NEEDS_REVIEW':
            if not paid:state='LOCAL_RULES_NEEDS_REVIEW'
            elif all(c.get('status')=='METERED' and c.get('http_status')==200 for c in paid):state='MODEL_OUTPUT_NEEDS_REVIEW'
            else:state='UNRESOLVED_BUSINESS_OR_PROVIDER_FAILURE'
        else:state='UNRESOLVED_BUSINESS_OR_PROVIDER_FAILURE'
        rows.append({'task':task,'source_status':stage['status'],'normalized_state':state,'provider_calls':len(paid)})
    if any(c.get('stage') not in seen for c in calls):raise ValueError('Receipt has no matching stage')
    recommendations=[]
    def propose(key,title,basis,acceptance):
        recommendations.append({'id':key,'status':'PROPOSED_NOT_APPLIED','title':title,
                                'basis_tasks':basis,'acceptance':acceptance})
    blocked=[r['task'] for r in rows if r['normalized_state'] in ('PARTIAL_POLICY_BLOCK','POLICY_BLOCK')]
    if blocked:propose('stage_preflight','按完整阶段预检请求和预算',blocked,
        '保留实际业务策略，先检查后续步骤的输入输出边界；不裁剪提示或绕过保护，未完成阶段不得通过。')
    partial=[r['task'] for r in rows if r['normalized_state']=='PARTIAL_POLICY_BLOCK']
    if partial:propose('partial_step_review','把中间步骤和完整交付分开复核',partial,
        '中间响应绑定原始响应摘要；中间标签不修改整阶段未完成状态。')
    prerequisites=[r['task'] for r in rows if r['normalized_state']=='BUSINESS_PRECONDITION']
    if prerequisites:propose('route_readiness','在开始前核对业务前置条件',prerequisites,
        '逐项记录缺少的材料或能力并明确阻断原因，不用替身成功补齐真实缺口。')
    missing=sorted(TASKS-seen)
    if missing:propose('task_coverage','补齐缺少的角色任务证据',missing,
        '每个任务有冻结来源、实际执行回执和可复核产物，离线规则与真实模型分开统计。')
    propose('human_calibration','完成独立人工标注校准',sorted(seen),
        '使用冻结复核包导入独立标签，未标注一致率保持null；该建议本身不批准发布。')
    return {'schema_version':'writing-pilot-analysis-v1','provider_calls':len(calls),'usage':totals,
            'peak_estimate_cny':peak,'cost_basis':'2026-11-25 DeepSeek Flash peak input 2/output 8 CNY per million; not invoice',
            'stages':rows,'unobserved_tasks':missing,'recommendations':recommendations,
            'coverage_basis':'Task appearance only; not proof of completed execution or real model quality coverage',
            'semantic_quality':'NEEDS_REVIEW','release_approval':False,
            'limits':['Reported receipts require independent evidence audit.','No baseline comparison or human quality labels are inferred.']}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    source=args.report.resolve();destination=args.output.resolve()
    if not source.is_relative_to(ROOT) or not destination.is_relative_to(ROOT):
        parser.error('Files must stay inside evaluation project')
    data=source.read_bytes();result=analyze(json.loads(data))
    result['source_report_sha256']=hashlib.sha256(data).hexdigest()
    destination.parent.mkdir(parents=True,exist_ok=True)
    with destination.open('x',encoding='utf8') as stream:json.dump(result,stream,ensure_ascii=False,indent=2)
    print(json.dumps({'report':str(destination),'recommendations':len(result['recommendations']),'release_approval':False}))


if __name__=='__main__':main()
