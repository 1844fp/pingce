"""Conservative paired evaluation of proposed agent optimizations."""


def compare_optimization(baseline, candidate):
    report = {'schema_version': 'agent-optimization-v1', 'baseline_id': baseline.get('id'),
              'candidate_id': candidate.get('id'), 'comparable': False, 'gate': 'FAIL',
              'reasons': [], 'agents': [], 'limits': [
                  '评分变化不证明优化的因果效果；候选不能覆盖原实验',
                  '合成或缺失证据不证明真实模型收益']}
    specs = [r.get('spec', {}) for r in (baseline, candidate)]
    for key in ('dataset', 'repetitions', 'evaluator_version', 'evaluator_hash'):
        if key not in specs[0] or key not in specs[1] or specs[0][key] != specs[1][key]:
            report['reasons'].append('冻结依赖不一致或缺失：' + key)
    if report['reasons']:
        return report
    cases = specs[0]['dataset'].get('cases', [])
    repetitions = specs[0]['repetitions']
    if not cases or not isinstance(repetitions, int) or isinstance(repetitions, bool) or repetitions < 1:
        report['reasons'].append('空样本或非法重复次数')
        return report
    expected = {(c['id'], n) for c in cases for n in range(repetitions)}
    maps = []
    for run in (baseline, candidate):
        results = run.get('results', [])
        mapped = {(r.get('case_id'), r.get('repetition', 0)): r for r in results}
        if run.get('status') != 'COMPLETED' or len(results) != len(expected) or set(mapped) != expected:
            report['reasons'].append('实验未完整执行或存在重复/缺失结果')
            return report
        maps.append(mapped)
    report['comparable'] = True
    pending, failed, synthetic = False, False, False
    groups = {}
    for case in cases:
        inputs = case.get('input') if isinstance(case.get('input'), dict) else {}
        agent_id = inputs.get('agent_id') or 'unattributed'
        task_id = inputs.get('task_id') or 'unattributed'
        group = groups.setdefault((agent_id, task_id), {'agent_id': agent_id, 'task_id': task_id,
                                 'improved': 0, 'regressed': 0, 'changes': []})
        if 'unattributed' in (agent_id, task_id):
            pending = True
        for n in range(repetitions):
            pair = [m[(case['id'], n)] for m in maps]
            for index, result in enumerate(pair):
                output = result.get('output')
                if isinstance(output, dict) and output.get('evidence_mode') == 'synthetic':
                    synthetic = True
                if result.get('error_type') or result.get('status') == 'ERROR':
                    pending = True
                if index == 1 and result.get('status') == 'FAIL':
                    failed = True
                if not result.get('scores') or output is None or result.get('status') not in ('PASS','FAIL'):
                    pending = True
            score_maps = [{s.get('metric'): s for s in r.get('scores', [])} for r in pair]
            if any(len(m) != len(r.get('scores', [])) for m, r in zip(score_maps, pair)):
                pending = True
            if set(score_maps[0]) != set(score_maps[1]):
                pending = True
            for metric in sorted(set(score_maps[0]) | set(score_maps[1]), key=str):
                before, after = [m.get(metric, {}).get('status', 'MISSING') for m in score_maps]
                if before not in ('PASS','FAIL') or after not in ('PASS','FAIL'):
                    pending = True
                if after == 'FAIL':
                    failed = True
                group['improved'] += int(before == 'FAIL' and after == 'PASS')
                group['regressed'] += int(before == 'PASS' and after == 'FAIL')
                group['changes'].append({'case_id':case['id'], 'repetition':n, 'metric':metric,
                                         'before':before, 'after':after})
    for spec in specs:
        adapter = spec.get('target', {}).get('adapter', '')
        if 'offline' in str(adapter) or adapter in {
            'fixture', 'yanxu-local', 'yanxu-workflow', 'yanxu-lifecycle',
            'yanxu-boundaries', 'yanxu-knowledge', 'yanxu-browser', 'data-platform-local',
        }:
            synthetic = True
    report['agents'] = list(groups.values())
    report['synthetic'] = synthetic
    report['gate'] = 'FAIL' if failed else 'NEEDS_REVIEW' if pending or synthetic else 'PASS'
    if pending:
        report['reasons'].append('错误、未归属、缺失证据或待复核评分尚未解决')
    if synthetic:
        report['reasons'].append('合成结果仅验证规则，不可判定真实优化通过')
    report['validated_improvement'] = report['gate'] == 'PASS' and any(g['improved'] for g in groups.values())
    return report
