"""Compare configured diagnostic tasks with the business registry and latest run."""
import json
import subprocess
from pathlib import Path
from integrations.yanxu.agent_quality import catalog
from integrations.yanxu.agent_adapter import template, get_manifest
from apps.api.agent_diagnostics import classify

ROOT = Path(__file__).resolve().parents[2]


def registry_status():
    try:
        process = subprocess.run(['node', str(ROOT/'integrations/yanxu/inspect_team.mjs')],
                                 cwd=ROOT, capture_output=True, text=True, encoding='utf-8', timeout=15, check=True)
        actual = json.loads(process.stdout)['agents']
        configured = {a['id']: set(a['tasks']) for a in catalog()['agents'] if a.get('runtime') != 'local_only'}
        current = {a['id']: set(a['tasks']) for a in actual} == configured
        return current, actual, None
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        return False, [], '无法读取业务角色目录；不能确认角色全覆盖'


def inspect(records, evaluator_hash):
    from apps.api.main import Dataset
    wanted = Dataset.model_validate(template()).model_dump()
    try:manifest = get_manifest()
    except OSError:manifest = None
    history = [r for r in records if r['spec'].get('evaluator_version') == 'yanxu-agent-v1'
               and r['spec'].get('evaluator_hash') == evaluator_hash
               and r['spec']['dataset']['cases'] == wanted['cases']
               and r['spec']['target'].get('manifest') == manifest
               and r['spec']['target']['adapter'] == 'yanxu-agent-offline']
    latest = history[0] if history else None
    results = latest.get('results', []) if latest else []
    case_map={c['id']:c for c in wanted['cases']}
    current, actual, error = registry_status()
    if manifest is None:
        current=False
        error='无法读取当前业务源码版本；不复用历史覆盖结果'
    names = {a['id']: a['name'] for a in actual}
    agents = []
    for agent in catalog()['agents']:
        tasks = []
        for task in agent['tasks']:
            ids = {c['id'] for c in wanted['cases'] if c['input']['agent_id'] == agent['id'] and c['input']['task_id'] == task}
            observed = [r for r in results if r['case_id'] in ids]
            tasks.append({'id': task, 'configured_cases': len(ids),
                          'executed_cases': len({r['case_id'] for r in observed}),
                          'failures': sum(r['status'] in ('FAIL','ERROR') for r in observed),
                          'verified_cases':len({r['case_id'] for r in observed if classify(case_map[r['case_id']],r)=='VERIFIED'}),
                          'execution_errors':sum(classify(case_map[r['case_id']],r)=='EXECUTION_ERROR' for r in observed),
                          'needs_review': sum(r['status']=='NEEDS_REVIEW' for r in observed),
                          'real_quality_validated': False})
        agents.append({'id': agent['id'], 'name': names.get(agent['id'], agent['id']),
                       'runtime': agent.get('runtime', 'website'), 'tasks': tasks})
    return {'schema_version': 'writing-agent-coverage-v1', 'agents': agents,
            'configured_cases': len(wanted['cases']), 'evidence_mode': 'synthetic',
            'verified_cases':len({r['case_id'] for r in results if classify(case_map[r['case_id']],r)=='VERIFIED'}),
            'latest_run_id': latest['id'] if latest else None,
            'source_catalog_current': current, 'source_error': error,
            'limits': ['配置覆盖不代表真实质量通过；负向合成样本失败是预期诊断结果',
                       '只统计当前评分器、源码和完整模板匹配的最新离线实验',
                       '真实生成质量与全链路行为有效性须接入真实产物及独立证据后核验']}
