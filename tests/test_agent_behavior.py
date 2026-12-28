from apps.api.agent_behavior import evaluate
from apps.api.agent_behavior import validate_case, contract_for
import pytest


@pytest.mark.parametrize('contract', [[], {'allowed_tools': {}}, {'max_calls': []}, {'max_calls': {'a': True}}, {'max_total_calls': -1}, {'required_handoffs': [{}]}, {'task_id': []}])
def test_bad_contract_rejected(contract):
    with pytest.raises(ValueError):
        validate_case({'input': {'behavior_contract': contract}})


def test_cancel_retry_and_false_completion():
    case = {'input': {'behavior_contract': contract_for('writer', 'task')}}
    event = {'kind': 'tool', 'name': 'read', 'status': 'ERROR', 'input_sha': 'x'}
    out = {'process_events': [event, {'kind': 'cancel'}, event], 'task_completed': True, 'output': {}}
    scores = {s['metric']: s['status'] for s in evaluate(case, out)}
    assert all(scores['process:' + name] == 'FAIL' for name in ['after_cancel', 'failed_retries', 'completion'])


def test_missing_trace_never_passes():
    assert all(s['status'] == 'NEEDS_REVIEW' for s in evaluate({'input': {}}, {}))


def test_declared_success_never_proves_validity():
    case = {'input': {'behavior_contract': {'required_actions': ['search']}}}
    out = {'process_trace_complete': True, 'process_events': [{'kind': 'tool', 'name': 'search', 'status': 'OK'}], 'task_completed': True, 'artifact': 'text'}
    assert not any(s['status'] == 'PASS' for s in evaluate(case, out))


def test_failures_drift_budget_and_repetition():
    case = {'input': {'behavior_contract': {'task_id': 'a', 'allowed_tools': ['read'], 'max_total_calls': 1, 'max_repeated_calls': 1}}}
    event = {'kind': 'tool', 'name': 'write', 'status': 'ERROR', 'input_sha': 'same', 'task_id': 'b'}
    scores = {s['metric']: s['status'] for s in evaluate(case, {'process_events': [event, event]})}
    for metric in ['tool_failures', 'task_alignment', 'allowed_tools', 'total_calls', 'repeated_calls']:
        assert scores['process:' + metric] == 'FAIL'


def test_broken_handoff_is_failure():
    case = {'input': {'behavior_contract': {'required_handoffs': [{'from_agent': 'a', 'to_agent': 'b', 'required_fields': ['artifact']}]}}}
    out = {'process_trace_complete': True, 'process_events': [{'kind': 'handoff', 'from_agent': 'a', 'to_agent': 'b', 'status': 'OK', 'payload': {}}]}
    assert any(s['status'] == 'FAIL' and 'handoff' in s['metric'] for s in evaluate(case, out))
