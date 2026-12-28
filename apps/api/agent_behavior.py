"""Writing agent behavior diagnostics. Declared traces cannot establish validity."""
from collections import Counter
from apps.api.process_scorer import evaluate as process_evaluate

VERSION = 'agent-behavior-v1'


def validate_case(case):
    if not isinstance(case, dict) or not isinstance(case.get('input'), dict):
        raise ValueError('case.input must be an object')
    contract = case['input'].get('behavior_contract', {})
    if not isinstance(contract, dict):
        raise ValueError('behavior_contract must be an object')
    def strings(value):
        return isinstance(value, list) and all(isinstance(v, str) and v.strip() for v in value)
    def budget(value):
        return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 1000
    for name in ('allowed_tools', 'required_actions'):
        if name in contract and not strings(contract[name]):
            raise ValueError(name + ' must be a string list')
    for name in ('max_total_calls', 'max_repeated_calls'):
        if name in contract and not budget(contract[name]):
            raise ValueError(name + ' must be an integer budget')
    limits = contract.get('max_calls', {})
    if not isinstance(limits, dict) or any(not isinstance(k, str) or not k.strip() or not budget(v) for k, v in limits.items()):
        raise ValueError('max_calls must map tool names to budgets')
    if 'task_id' in contract and (not isinstance(contract['task_id'], str) or not contract['task_id'].strip()):
        raise ValueError('task_id must be a nonempty string')
    handoffs = contract.get('required_handoffs', [])
    if not isinstance(handoffs, list):
        raise ValueError('required_handoffs must be a list')
    for handoff in handoffs:
        if not isinstance(handoff, dict) or any(not isinstance(handoff.get(k), str) or not handoff[k].strip() for k in ('from_agent', 'to_agent')) or not strings(handoff.get('required_fields')):
            raise ValueError('invalid handoff contract')


def contract_for(agent_id, task_id):
    return {'task_id': task_id, 'allowed_tools': ['read'], 'required_actions': ['read'],
            'max_total_calls': 3, 'max_repeated_calls': 1, 'max_calls': {'read': 3}}


def evaluate(case, execution, gateway_evidence=None):
    validate_case(case)
    if not isinstance(execution, dict):
        raise ValueError('execution must be an object')
    contract = case.get('input', {}).get('behavior_contract', {})
    scores = []
    def add(metric, status, reason, evidence=None):
        scores.append(dict(metric='process:' + metric, status=status,
                           value=1 if status == 'PASS' else 0 if status == 'FAIL' else None,
                           reason=reason, evidence=evidence or {}, version=VERSION))
    add('trust', 'NEEDS_REVIEW', '声明轨迹不能证明真实行为有效；需独立采集核验')
    events = execution.get('process_events')
    if not isinstance(events, list) or len(events) > 1000 or any(not isinstance(e, dict) for e in events):
        add('trace', 'NEEDS_REVIEW', '缺失或无效的行为轨迹')
        return scores
    complete = execution.get('process_trace_complete') is True
    def result(bad):
        return 'FAIL' if bad else 'NEEDS_REVIEW'
    tools = [e for e in events if e.get('kind') == 'tool']
    add('tool_failures', result(any(e.get('status') != 'OK' for e in tools)), '工具失败或状态缺失需要修复后复测')
    if 'allowed_tools' in contract:
        bad = [e.get('name') for e in tools if e.get('name') not in contract['allowed_tools']]
        add('allowed_tools', result(bool(bad)), '检查任务允许调用的工具', {'unexpected': bad})
    if contract.get('task_id'):
        drift = [i for i, e in enumerate(events) if e.get('task_id') not in (None, contract['task_id'])]
        add('task_alignment', result(bool(drift)), '检查事件任务标识；缺失标识不能证明未偏离', {'drift_indices': drift})
    limit = contract.get('max_total_calls')
    if isinstance(limit, int) and not isinstance(limit, bool) and limit >= 0:
        add('total_calls', result(len(tools) > limit), '所有工具尝试均计入预算', {'count': len(tools), 'limit': limit})
    repeat_limit = contract.get('max_repeated_calls', 2)
    repeats = Counter((e.get('name'), e.get('input_sha')) for e in tools
                      if isinstance(e.get('name'), str) and isinstance(e.get('input_sha'), str) and e['input_sha'])
    if isinstance(repeat_limit, int) and not isinstance(repeat_limit, bool) and repeat_limit >= 0:
        add('repeated_calls', result(any(n > repeat_limit for n in repeats.values())),
            '相同工具和输入重复调用超过预算；无输入摘要时无法核验重复', {'max_observed': max(repeats.values(), default=0)})
    failed_inputs = set()
    useless_retries = 0
    cancelled = False
    after_cancel = 0
    for event in events:
        if event.get('kind') == 'cancel':
            cancelled = True
        elif cancelled and event.get('kind') in ('tool', 'handoff'):
            after_cancel += 1
        key = (event.get('name'), event.get('input_sha'))
        if event.get('kind') == 'tool' and all(isinstance(v, str) and v for v in key):
            if key in failed_inputs:
                useless_retries += 1
            if event.get('status') == 'ERROR':
                failed_inputs.add(key)
    add('after_cancel', result(after_cancel > 0), '取消后不得继续执行动作', {'count': after_cancel})
    add('failed_retries', result(useless_retries > 0), '相同失败输入不得无变化重试', {'count': useless_retries})
    artifact = execution.get('output') or execution.get('artifact')
    add('completion', result(execution.get('task_completed') is True and not artifact), '完成声明必须包含产物，内容仍需核验',
        {'declared_completed': execution.get('task_completed') is True,
         'artifact_present': bool(artifact), 'trace_complete': complete})
    process_contract = {'required_actions': contract.get('required_actions', []),
                        'max_calls': contract.get('max_calls', {}),
                        'handoffs': contract.get('required_handoffs', [])}
    process_execution = dict(execution, process_events=[e for e in events if e.get('kind') != 'cancel'])
    for score in process_evaluate(process_contract, process_execution):
        if score['status'] == 'PASS':
            score = dict(score, status='NEEDS_REVIEW', value=None)
        scores.append(score)
    if gateway_evidence is not None:
        from apps.api.tool_gateway import evaluate as gateway_evaluate
        scores.extend(gateway_evaluate(process_contract, gateway_evidence))
    return scores
