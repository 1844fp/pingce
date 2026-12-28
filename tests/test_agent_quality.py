from integrations.yanxu.agent_quality import catalog, cases, execute, evaluate


def test_every_registered_task_has_three_scenarios():
    assert len(catalog()['agents']) == 10
    assert len(cases()) == 51
    assert len({c['id'] for c in cases()}) == 51
    for case in cases():
        scores = evaluate(case, execute(case))
        assert any(s['status'] == 'NEEDS_REVIEW' for s in scores)
        assert any(s['status'] == 'FAIL' for s in scores) == (case['input']['scenario'] == 'invalid')


def test_unknown_assignment_fails():
    assert evaluate({'input': {'agent_id':'writing', 'task_id':'dataset'}}, {})[0]['status'] == 'FAIL'


def test_frozen_values_citations_and_versions():
    for agent, task, constraints, metric in [
        ('charts','dataset',{'expected_values':{'statistics':12}},'quality:expected_value:statistics'),
        ('ppt','defense',{'expected_source_version':'current'},'quality:source_version'),
        ('writing','rewrite',{'required_terms':['[12]']},'quality:required_term')]:
        case={'input':{'agent_id':agent,'task_id':task,'scenario':'valid','quality_constraints':constraints}}
        assert any(s['metric']==metric and s['status']=='FAIL' for s in evaluate(case,execute(case)))
