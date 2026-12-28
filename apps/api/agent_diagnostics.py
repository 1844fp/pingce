"""Verify diagnostic detections, independently of the experiment release gate."""

FAIL_METRICS = {
    'invalid': 'quality:required_fields',
    'tool_error': 'process:tool_failures',
    'duplicate_calls': 'process:repeated_calls',
    'task_drift': 'process:task_alignment',
    'unauthorized_tool': 'process:allowed_tools',
    'budget_exceeded': 'process:total_calls',
    'cancelled_action': 'process:after_cancel',
}
REVIEW_METRICS = {
    'valid': 'quality:semantic_review',
    'missing_evidence': 'quality:evidence',
    'missing_trace': 'process:trace',
}


def classify(case, result):
    if not result or result.get('status') in ('QUEUED', 'RUNNING', 'CANCELLED'):
        return 'PENDING'
    scores = result.get('scores', [])
    if result.get('error_type') or result.get('status') == 'ERROR':
        return 'EXECUTION_ERROR'
    if not isinstance(scores, list) or any(not isinstance(s, dict) for s in scores):
        return 'MISMATCH'
    if any(s.get('status') == 'ERROR' for s in scores):
        return 'EXECUTION_ERROR'
    if not scores:
        return 'PENDING'
    scenario = case.get('input', {}).get('scenario')
    metric = FAIL_METRICS.get(scenario)
    if scenario == 'missing_handoff':
        source = case['input']['agent_id']
        destination = 'writing' if source == 'manager' else 'manager'
        metric = 'process:handoff:' + source + '->' + destination
    if metric:
        return 'VERIFIED' if result.get('status') == 'FAIL' and any(
            s.get('metric') == metric and s.get('status') == 'FAIL' for s in scores) else 'MISMATCH'
    if scenario in REVIEW_METRICS:
        expected = REVIEW_METRICS[scenario]
        return 'VERIFIED' if result.get('status') == 'NEEDS_REVIEW' and not any(
            s.get('status') in ('FAIL', 'ERROR') for s in scores) and any(
            s.get('metric') == expected and s.get('status') == 'NEEDS_REVIEW' for s in scores) else 'MISMATCH'
    return 'MISMATCH'
