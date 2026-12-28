"""Bounded, local writing diagnostics. No release authority or model credentials."""
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import time
import uuid
from threading import Event, Lock

from apps.api.langfuse_bridge import begin_sample

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / 'apps/agentops'
SOURCE = 'aae9b9d522d10383d9011d7400a1fd4f8aea3f3294779cc5542f5e8d71df5e8d'
LABELS = {'topic': '方法类型冲突', 'plan': '引文定位失败', 'chapter': '章节证据编号错误'}
ENGINES = ('rules', 'langgraph', 'pi')
_lock = Lock()
_active = {}


def verified_plans():
    """Pair a policy receipt with an independent, zero-call rerun of the same candidate."""
    runs = {}
    for path in (ROOT / 'reports').glob('writing-plan-*.json'):
        try:
            data = json.loads(path.read_bytes())
            key = str(uuid.UUID(path.stem.removeprefix('writing-plan-')))
            if (data['id'] == key and data['source'] == SOURCE and data.get('completed') is True
                    and data['status'] == 'NEEDS_REVIEW' and data['release_approved'] is False):
                runs[key] = data
        except (OSError, ValueError, KeyError, TypeError):
            continue
    results = {}
    for check in runs.values():
        if check.get('mode') != '--verify' or check.get('model_calls') != 0:
            continue
        try:
            original = runs[check['prior']]
            if (original['mode'] != '--subscription' or original['model_calls'] != 1
                    or original['model_input'] != 'generic-only'
                    or any(original[k] != check[k] for k in
                           ('candidate_sha256', 'versions', 'frozen', 'changes', 'policy'))):
                continue
            usage = original['receipt']['usage']
            tokens = usage['input_tokens'] + usage['output_tokens']
            if type(tokens) is not int or tokens != usage['total_tokens'] or tokens <= 0:
                continue
            stages = []
            for label in ('R7', 'R10'):
                row = check['versions'][label]
                stages.append({'version': label, 'baseline': row['baseline'] == 'accepted',
                               'quotes_only': row['quotes_only'] == 'accepted',
                               'candidate': row['candidate'] == 'accepted',
                               'blocked_unknown': row['unknown_id'] == '章节引用未知证据',
                               'stable': row['baseline'] == row['baseline_again']})
            results[original['id']] = {'id': original['id'], 'created': str(original['created']),
                                       'tokens': tokens, 'stages': stages, 'changes': len(check['changes'])}
        except (KeyError, TypeError):
            continue
    return sorted(results.values(), key=lambda row: row['created'], reverse=True)[:20]


def subscription_reports():
    """Only local CLI runs for the writing site's default project. Never expose prompts."""
    reports = []
    for path in (ROOT / 'reports').glob('agentops-gpt-*.json'):
        try:
            data = json.loads(path.read_bytes())
            if (data['mode'] != 'subscription-gpt' or data['source'] != SOURCE
                    or not data.get('completed') or data['release_approved'] is not False
                    or data['id'] != str(uuid.UUID(path.stem.removeprefix('agentops-gpt-')))):
                continue
            calls = data['calls']
            if [c['stage'] for c in calls] != ['pi', 'langgraph', 'opencode']:
                continue
            total = sum(c['usage']['input_tokens'] + c['usage']['output_tokens'] for c in calls)
            if total != data['total_tokens'] or not all(c['model'] == data['model'] for c in calls):
                continue
            reports.append({
                'id': data['id'], 'created': data['created'], 'model': data['model'],
                'tokens': total, 'calls': len(calls),
                'checks': [{'version': v, 'before': int(data['baseline'][v]),
                            'after': int(data['candidate'][v])} for v in ('R7', 'R10')],
            })
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            continue
    return sorted(reports, key=lambda row: row['created'], reverse=True)[:20]


def cancel(project, request_id):
    with _lock:
        event = _active.get((project, request_id))
        if event is None:
            return False
        event.set()
        return True


def replay(project, request_id):
    event = Event()
    with _lock:
        if _active:
            return None
        _active[project, request_id] = event
    try:
        return run(event)
    finally:
        with _lock:
            del _active[project, request_id]


CHECKS = (
    (['A'], True), (['B', 'A'], True), (['unknown'], False),
    (['A', 'unknown'], False), ([], False),
)


def execute(script, directory):
    env = {k: os.environ[k] for k in ('PATH', 'SystemRoot', 'WINDIR') if k in os.environ}
    env.update(USERPROFILE=str(directory), HOME=str(directory), TEMP=str(directory), TMP=str(directory))
    result = subprocess.run(
        ['node', str(RUNTIME / script)], cwd=directory, env=env, timeout=40,
        capture_output=True, encoding='utf-8', check=True,
    )
    return json.loads(result.stdout)


def evaluate(policy):
    def accepts(ids):
        return bool(ids) and (not policy['require_known_evidence'] or set(ids) <= {'A', 'B'})
    return [accepts(ids) == expected for ids, expected in CHECKS]


def compare(patch):
    if not isinstance(patch, dict) or set(patch) != {'require_known_evidence'} or patch['require_known_evidence'] is not True:
        raise ValueError('unexpected patch')
    baseline = evaluate({'require_known_evidence': False})
    candidate = evaluate(patch)
    return {'scope': 'synthetic-policy', 'patch': patch, 'count': len(CHECKS),
            'baseline': sum(baseline), 'candidate': sum(candidate),
            'regressions': sum(a and not b for a, b in zip(baseline, candidate))}


def score(replay):
    expected = {f'{version}/{stage}': label for version in ('R7', 'R10', 'working_tree')
                for stage, label in LABELS.items()}
    rows = replay['rows']
    if replay['source_sha256'] != SOURCE or len(rows) != len(expected) or {r['id'] for r in rows} != set(expected):
        raise ValueError('frozen cohort mismatch')
    summary = {}
    for engine in ENGINES:
        times = sorted(row['elapsed_ms'][engine] for row in rows)
        if not all(math.isfinite(t) and t >= 0 for t in times):
            raise ValueError('invalid timing')
        summary[engine] = {'matched': sum(row[engine] == expected[row['id']] for row in rows),
                           'p95_ms': round(times[math.ceil(.95 * len(times)) - 1], 3)}
    return summary


def run(cancelled=None):
    trace = uuid.uuid4().hex
    report = dict(trace_id=trace, mode='offline-replay', model_calls=0, cost=None,
                  tokens=None, release_approved=False, status='NEEDS_REVIEW', stages=[],
                  versions=json.loads((RUNTIME / 'package.json').read_text())['dependencies'])
    files = [RUNTIME / name for name in ('runtime.mts', 'repair.mts', 'package-lock.json')] + [Path(__file__)]
    report['frozen'] = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    (ROOT / 'work').mkdir(exist_ok=True)
    with TemporaryDirectory(dir=ROOT / 'work', ignore_cleanup_errors=True) as folder:
        directory = Path(folder)
        for stage in ('planner', 'diagnosis', 'evaluator', 'repair', 'optimization'):
            if cancelled and cancelled.is_set():
                report['status'] = 'CANCELLED'
                break
            start = time.monotonic()
            span = begin_sample(trace, stage, 0, {'trace_id': trace, 'agent_name': stage})
            item = {'name': stage, 'parent': trace, 'status': 'COMPLETED'}
            try:
                if stage == 'planner':
                    source = ROOT / 'reports' / f'writing-validator-replay-{SOURCE[:16]}.json'
                    if hashlib.sha256(source.read_bytes()).hexdigest() != SOURCE:
                        raise ValueError('source changed')
                    report['plan'] = {'source': SOURCE, 'turn_limit': 2, 'engines': list(ENGINES)}
                elif stage == 'diagnosis':
                    report['replay'] = execute('runtime.mts', directory)
                elif stage == 'evaluator':
                    report['summary'] = score(report['replay'])
                elif stage == 'repair':
                    if not all(s['matched'] == len(report['replay']['rows']) for s in report['summary'].values()):
                        item['status'] = 'BLOCKED'
                        report['recommendation'] = '诊断结果不一致，停止候选验证'
                        break
                    (directory / 'baseline.json').write_text('{"require_known_evidence":false}')
                    repair = execute('repair.mts', directory)
                    report['transport'] = repair['transport']
                    report['comparison'] = compare(repair['patch'])
                else:
                    outcome = report['comparison']
                    report['recommendation'] = (
                        '保留候选规则，提交独立业务样本复核'
                        if not outcome['regressions'] and outcome['candidate'] > outcome['baseline']
                        else '停止候选，复查失败样本')
                if cancelled and cancelled.is_set():
                    item['status'] = report['status'] = 'CANCELLED'
                    report.pop('recommendation', None)
                    break
            except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as exc:
                item.update(status='ERROR', error_class=type(exc).__name__,
                            error_type='TARGET_ERROR' if stage in ('diagnosis', 'repair') else 'EVALUATOR_ERROR')
                report['status'] = 'ERROR'
                break
            finally:
                item['elapsed_ms'] = round((time.monotonic() - start) * 1000, 2)
                item['export'] = span.finish(item)['status']
                report['stages'].append(item)
    return report
