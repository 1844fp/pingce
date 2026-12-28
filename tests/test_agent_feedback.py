from copy import deepcopy
from apps.api.agent_feedback import build_feedback


def test_attribution_evidence_and_immutable_report():
    run = {'id': 'r', 'status': 'COMPLETED', 'spec': {'dataset': {'cases': [
        {'id': 'c', 'input': {'agent_id': 'writer'}}]}}, 'results': [
        {'case_id': 'c', 'scores': [{'metric': 'citation', 'status': 'FAIL'}],
         'output': {'agent_id': 'other'}}]}
    before = deepcopy(run)
    agent = build_feedback(run)['agents'][0]
    assert agent['agent_id'] == 'writer'
    assert agent['quality_findings'][0]['metric'] == 'citation'
    assert agent['behavior_findings'][0]['status'] == 'NEEDS_REVIEW'
    assert agent['optimization_proposals'][0]['state'] == 'PROPOSED'
    assert run == before


def test_errors_are_not_quality_optimization_evidence():
    run = {'id': 'r', 'status': 'RUNNING', 'spec': {'dataset': {'cases': []}},
           'results': [{'case_id': 'c', 'scores': [], 'error_type': 'TARGET_ERROR'}]}
    report = build_feedback(run)
    agent = report['agents'][0]
    assert report['run_status'] == 'RUNNING'
    assert agent['agent_id'] == 'unattributed'
    assert '不据此调整写作提示词' in agent['optimization_proposals'][0]['action']


def test_missing_execution_and_scalar_inputs_do_not_disappear():
    run={'id':'r','status':'QUEUED','spec':{'dataset':{'cases':[{'id':'c','input':'text'}]},'repetitions':2},'results':[]}
    group=build_feedback(run)['agents'][0]
    assert group['agent_id']=='unattributed'
    assert group['samples']==2
    assert all(f['status']=='NEEDS_REVIEW' for f in group['quality_findings'])
