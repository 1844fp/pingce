"""Evidence-linked recommendations; never modifies agents or experiment verdicts."""


def build_feedback(run):
    cases = {c['id']: c for c in run['spec']['dataset']['cases']}
    groups = {}
    results = list(run.get('results', []))
    observed = {(r['case_id'], r.get('repetition', 0)) for r in results}
    for case in cases.values():
        for repetition in range(run['spec'].get('repetitions', 1)):
            if (case['id'], repetition) not in observed:
                results.append({'case_id': case['id'], 'repetition': repetition, 'scores': [
                    {'metric': 'execution:missing', 'status': 'NEEDS_REVIEW', 'reason': '样本尚无执行结果，不能宣称已覆盖'}]})
    for result in results:
        case = cases.get(result['case_id'], {})
        # Attribution must come from the frozen test input, not model self-report.
        inputs = case.get('input') if isinstance(case.get('input'), dict) else {}
        agent = inputs.get('agent_id') or 'unattributed'
        if not isinstance(agent, str):
            agent = 'unattributed'
        group = groups.setdefault(agent, {'agent_id': agent, 'samples': 0,
                                         'quality_findings': [], 'behavior_findings': [],
                                         'optimization_proposals': []})
        group['samples'] += 1
        scores = list(result.get('scores', []))
        if result.get('error_type'):
            scores.append({'metric': result['error_type'], 'status': 'ERROR',
                           'reason': result.get('error', '')})
        if not scores:
            scores.append({'metric': 'missing_scores', 'status': 'NEEDS_REVIEW',
                           'reason': '缺少评分证据'})
        if not any(s.get('metric', '').startswith(('process:', 'gateway:', 'behavior:')) for s in scores):
            scores.append({'metric': 'process:missing_evidence', 'status': 'NEEDS_REVIEW',
                           'reason': '未提供行为评分，不能认定行为有效'})
        for score in scores:
            if score.get('status') in ('PASS', 'NOT_APPLICABLE'):
                continue
            metric = score.get('metric', 'unknown')
            behavior = metric.startswith(('process:', 'gateway:', 'behavior:'))
            finding = {'case_id': result['case_id'], 'repetition': result.get('repetition', 0),
                       'metric': metric, 'status': score.get('status', 'NEEDS_REVIEW'),
                       'reason': score.get('reason', ''), 'task_id': inputs.get('task_id'),
                       'details': score.get('evidence', {})}
            group['behavior_findings' if behavior else 'quality_findings'].append(finding)
            if finding['status'] == 'ERROR':
                action = '先排查目标调用或评分器故障，恢复后重跑；不据此调整写作提示词'
            elif 'handoff' in metric:
                action = '补齐交接必填字段和成功确认，并增加缺失字段回归样本'
            elif any(term in metric for term in ('max_calls', 'budget', 'repeat')):
                action = '设置调用预算与重复调用终止条件，复测失败调用也计入预算'
            elif behavior:
                action = '核对必要动作与可信工具日志，补齐缺失行为证据后复测'
            else:
                action = '针对该失败维度补充任务约束、证据要求及输出检查，并进行人工质量复核'
            group['optimization_proposals'].append({
                'evidence': finding, 'action': action, 'state': 'PROPOSED',
                'priority': 'P1' if finding['status'] in ('FAIL', 'ERROR') else 'P2',
                'validation': '创建新目标版本，对冻结样本进行前后对比；原失败消除且无新增失败，待复核项须完成复核',
            })
    return {'schema_version': 'agent-feedback-v1', 'run_id': run['id'],
            'run_status': run['status'], 'agents': list(groups.values()),
            'evidence_mode': 'synthetic' if run['spec'].get('target', {}).get('adapter')=='yanxu-agent-offline' else 'requires_evidence_review',
            'limits': ['规则建议不代表已验证优化；未自动修改业务 Agent',
                       '缺少冻结 input.agent_id 的样本不能归属具体 Agent',
                       '离线结果不代表真实模型能力；声明轨迹不等于可信行为审计']}
