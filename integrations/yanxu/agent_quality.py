"""Synthetic contract coverage, not a measurement of live model quality."""
import json
from pathlib import Path

VERSION = 'yanxu-agent-v1'


def catalog():
    data = json.loads(Path(__file__).with_name('agent_catalog.json').read_text(encoding='utf-8'))
    extension = json.loads(Path(__file__).with_name('agent_catalog.v2.json').read_text(encoding='utf-8'))
    data['version'] = extension['version']
    data['agents'].extend(extension['additional_agents'])
    data['limits'].extend(extension['limits'])
    next(a for a in data['agents'] if a['id']=='integrity')['tasks'].append('expression')
    data['agents'] += [
        {'id':'database','tasks':['database'],'required_fields':['snapshot','sources','field_dictionary'],'dimensions':['只读边界','字段完整性','来源可追溯'],'runtime':'local_only'},
        {'id':'empirical','tasks':['empirical'],'required_fields':['code','results','author_confirmation'],'dimensions':['可复算性','统计解释','作者确认'],'runtime':'local_only'}]
    for agent in data['agents']:
        agent['task_metadata'] = {task: {'requires_model':agent['id'] in ('topic_generator','writing','ppt','academic_quality') or task=='expression', 'route_kind':agent.get('runtime','website')} for task in agent['tasks']}
    return data


def cases():
    return [{'id': f"{a['id']}-{task}-{scenario}",
             'input': {'agent_id': a['id'], 'task_id': task, 'scenario': scenario},
             'evaluation': VERSION, 'expected': None}
            for a in catalog()['agents'] for task in a['tasks']
            for scenario in ('valid', 'invalid', 'missing_evidence')]


def execute(case, spec=None):
    source = case['input']
    agent = next(a for a in catalog()['agents'] if a['id'] == source['agent_id'])
    artifact = {field: 'offline contract example' for field in agent['required_fields']}
    if source['agent_id']=='empirical':artifact['author_confirmation']=True
    if source['scenario'] == 'invalid':
        artifact[agent['required_fields'][0]] = ''
    if source['scenario'] == 'missing_evidence':
        artifact = None
    return {'output': artifact, 'evidence_mode': 'synthetic',
            'agent_id': source['agent_id'], 'task_id': source['task_id']}


def validate_case(case):
    source=case.get('input')
    if not isinstance(source,dict):raise ValueError('Agent input must be an object')
    agent=next((a for a in catalog()['agents'] if a['id']==source.get('agent_id')),None)
    if agent is None or source.get('task_id') not in agent['tasks']:raise ValueError('Unknown agent/task assignment')
    constraints=source.get('quality_constraints',{})
    if not isinstance(constraints,dict):raise ValueError('quality_constraints must be an object')
    if set(constraints)-{'required_terms','forbidden_terms','expected_values','expected_source_version'}:
        raise ValueError('Unknown quality constraint')
    for key in ('required_terms','forbidden_terms'):
        if key in constraints and (not isinstance(constraints[key],list) or any(not isinstance(v,str) or not v.strip() for v in constraints[key])):
            raise ValueError('Content constraints must be nonempty strings')
    if not isinstance(constraints.get('expected_values',{}),dict):raise ValueError('expected_values must be an object')
    if 'expected_source_version' in constraints and (not isinstance(constraints['expected_source_version'],str) or not constraints['expected_source_version'].strip()):
        raise ValueError('source version must be a nonempty string')


def evaluate(case, execution):
    def score(metric, status, reason):
        return {'metric': metric, 'status': status, 'value': 0 if status == 'FAIL' else None,
                'reason': reason, 'version': VERSION}
    source = case.get('input', {})
    agent = next((a for a in catalog()['agents'] if a['id'] == source.get('agent_id')), None)
    if not agent or source.get('task_id') not in agent['tasks']:
        return [score('quality:assignment', 'FAIL', '未知 Agent 或任务不属于该职责')]
    validate_case(case)
    artifact = execution.get('output')
    if not isinstance(artifact, dict):
        return [score('quality:evidence', 'NEEDS_REVIEW', '缺少任务产物证据')]
    def invalid(field):
        value=artifact.get(field)
        if field=='author_confirmation':return value is not True
        if value is None or isinstance(value,bool):return True
        if isinstance(value,str):return not value.strip()
        if isinstance(value,(list,dict)):return not value and field not in ('issues','blockers')
        return False
    missing = [field for field in agent['required_fields'] if invalid(field)]
    scores = []
    if missing:
        scores.append(score('quality:required_fields', 'FAIL', '缺少交付字段：' + ', '.join(missing)))
    constraints = source.get('quality_constraints', {})
    content = json.dumps(artifact, ensure_ascii=False)
    for term in constraints.get('required_terms', []):
        if term not in content:
            scores.append(score('quality:required_term', 'FAIL', '缺少必须保留内容：' + term))
    for term in constraints.get('forbidden_terms', []):
        if term in content:
            scores.append(score('quality:forbidden_term', 'FAIL', '含禁止内容：' + term))
    for field, expected in constraints.get('expected_values', {}).items():
        actual = artifact.get(field)
        if type(actual) is not type(expected) or actual != expected:
            scores.append(score('quality:expected_value:' + field, 'FAIL', '产物数值或字段与冻结依据不一致'))
    if 'expected_source_version' in constraints and artifact.get('source_version') != constraints['expected_source_version']:
        scores.append(score('quality:source_version', 'FAIL', '产物使用了陈旧或错误源版本'))
    scores.append(score('quality:semantic_review', 'NEEDS_REVIEW',
                        '字段齐全不等于质量通过；需依据真实产物复核：' + '、'.join(agent['dimensions'])))
    if execution.get('evidence_mode') == 'synthetic':
        scores.append(score('quality:synthetic', 'NEEDS_REVIEW', '合成样本只验证评测逻辑，不证明模型能力'))
    return scores
