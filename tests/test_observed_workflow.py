from integrations.yanxu.observed_workflow import observe


def test_real_workflow_observed_search():
    result = observe('references')
    assert result['completed']
    assert [(e['name'], e['status']) for e in result['events']] == [('search', 'OK')]
    assert result['events'][0]['input_sha'] and result['events'][0]['output_sha']


def test_real_search_failure_captured_without_retry():
    result = observe('search_error')
    assert result['error'] == 'search.injected'
    assert len(result['events']) == 1
    assert result['events'][0]['status'] == 'ERROR'


def test_cancel_blocks_dependency_and_missing_material_calls_none():
    result = observe('cancelled')
    assert not result['completed']
    assert all(e['status'] == 'BLOCKED' for e in result['events'])
    missing = observe('missing_material')
    assert missing['error'] == 'workflow.requirements'
    assert missing['events'] == []
