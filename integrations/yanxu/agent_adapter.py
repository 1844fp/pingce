"""Explicit synthetic diagnostics for each registered role; no model calls."""
from copy import deepcopy
import hashlib
from pathlib import Path
from integrations.yanxu import agent_quality

ROOT = Path(__file__).resolve().parents[2]
TEAM = Path('E:/AI/codex/writing-site/src/team.mjs')
BEHAVIOR_SCENARIOS = ('tool_error', 'duplicate_calls', 'task_drift', 'missing_handoff',
                      'unauthorized_tool', 'budget_exceeded', 'missing_trace', 'cancelled_action')


def get_manifest():
    paths = {name: ROOT / name for name in (
        'integrations/yanxu/agent_adapter.py', 'integrations/yanxu/agent_quality.py',
        'integrations/yanxu/agent_catalog.json', 'integrations/yanxu/agent_catalog.v2.json', 'apps/api/agent_behavior.py')}
    paths['business/team.mjs'] = TEAM
    return {'version': 'agent-diagnostics-v1', 'mode': 'synthetic',
            'files': {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in paths.items()}}


def contract(agent, task):
    return {'task_id': task, 'allowed_tools': ['artifact.inspect'],
            'required_actions': ['artifact.inspect'], 'max_calls': {'artifact.inspect': 2},
            'max_total_calls': 2, 'max_repeated_calls': 1,
            'required_handoffs': [{'from_agent': agent, 'to_agent': 'manager' if agent != 'manager' else 'writing',
                                  'required_fields': ['artifact', 'task_id']}]}


def template():
    base = deepcopy(agent_quality.cases())
    # A valid structural sample is reused only as diagnostic input, never as reference truth.
    for agent in agent_quality.catalog()['agents']:
        for task in agent['tasks']:
            for scenario in BEHAVIOR_SCENARIOS:
                base.append({'id': f'{agent["id"]}-{task}-{scenario}',
                             'input': {'agent_id': agent['id'], 'task_id': task, 'scenario': scenario}})
    for case in base:
        source = case['input']
        source['behavior_contract'] = contract(source['agent_id'], source['task_id'])
        case.update(evaluation='yanxu-agent-v1', expected=None,
                    tags=['synthetic', source['agent_id'], source['task_id'], source['scenario']])
    return {'name': '逐 Agent 质量与行为合成诊断', 'snapshot': 'writing-agents-diagnostics-v1', 'cases': base}


def execute(case, spec):
    if spec['target'].get('manifest') != get_manifest():
        raise ValueError('Agent diagnostic source drift; prepare a new immutable target')
    source = case['input']
    scenario = source['scenario']
    quality_case = deepcopy(case)
    if scenario in BEHAVIOR_SCENARIOS:
        quality_case['input']['scenario'] = 'valid'
    output = agent_quality.execute(quality_case, spec)
    task = source['task_id']
    event = {'kind': 'tool', 'name': 'artifact.inspect', 'status': 'OK', 'input_sha': 'synthetic-input', 'task_id': task}
    handoff = {'kind': 'handoff', 'from_agent': source['agent_id'],
               'to_agent': 'manager' if source['agent_id'] != 'manager' else 'writing',
               'payload': {'artifact': 'synthetic-artifact', 'task_id': task}, 'status': 'OK', 'task_id': task}
    events = [event, handoff]
    if scenario == 'tool_error': event['status'] = 'ERROR'
    elif scenario == 'duplicate_calls': events = [event, deepcopy(event), handoff]
    elif scenario == 'task_drift': event['task_id'] = 'unrelated-task'
    elif scenario == 'missing_handoff': handoff['payload'] = {}
    elif scenario == 'unauthorized_tool': event['name'] = 'unexpected.write'
    elif scenario == 'budget_exceeded':
        events = [{**event, 'input_sha': f'synthetic-{i}'} for i in range(3)] + [handoff]
    elif scenario == 'cancelled_action':
        events = [{'kind': 'cancel', 'task_id': task}, event, handoff]
    output.update(process_events=events, process_trace_complete=True,
                  task_completed=output.get('output') is not None,
                  usage={'source': 'synthetic', 'cost': 0, 'currency': 'USD'})
    if scenario == 'missing_trace':
        output.pop('process_events')
        output['process_trace_complete'] = False
    return output
