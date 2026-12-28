import pytest
from apps.api.agent_diagnostics import classify, FAIL_METRICS, REVIEW_METRICS


@pytest.mark.parametrize('scenario,metric', list(FAIL_METRICS.items()))
def test_specific_failure_required(scenario, metric):
    case = {'input': {'scenario': scenario}}
    assert classify(case, {'status': 'FAIL', 'scores': [{'metric': metric, 'status': 'FAIL'}]}) == 'VERIFIED'
    assert classify(case, {'status': 'FAIL', 'scores': [{'metric': 'unrelated', 'status': 'FAIL'}]}) == 'MISMATCH'


@pytest.mark.parametrize('scenario,metric', list(REVIEW_METRICS.items()))
def test_review_requires_expected_evidence(scenario, metric):
    case = {'input': {'scenario': scenario}}
    result = {'status': 'NEEDS_REVIEW', 'scores': [{'metric': metric, 'status': 'NEEDS_REVIEW'}]}
    assert classify(case, result) == 'VERIFIED'
    result['scores'].append({'metric': 'unrelated', 'status': 'FAIL'})
    assert classify(case, result) == 'MISMATCH'


def test_execution_error_and_pending_are_not_detection():
    case = {'input': {'scenario': 'invalid'}}
    assert classify(case, None) == 'PENDING'
    assert classify(case, {'status': 'ERROR', 'error_type': 'TARGET_ERROR'}) == 'EXECUTION_ERROR'
    assert classify(case, {'status': 'PASS', 'scores': [{'metric': 'quality:required_fields', 'status': 'PASS'}]}) == 'MISMATCH'


def test_handoff_exact_route():
    case = {'input': {'scenario': 'missing_handoff', 'agent_id': 'manager'}}
    result = {'status': 'FAIL', 'scores': [{'metric': 'process:handoff:manager->writing', 'status': 'FAIL'}]}
    assert classify(case, result) == 'VERIFIED'
