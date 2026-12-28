import copy
from uuid import uuid4
from scripts.check_gate import check
from scripts import check_site_gate


def report():
    return {'run':{'status':'COMPLETED','spec':{'target_id':'fixed','dataset':{'cases':[{'id':'one'}]},'repetitions':1},'summary':{'gate':'PASS'},'results':[{'case_id':'one','repetition':0,'status':'PASS','scores':[{'status':'PASS'}]}]}}


def test_gate_complete_and_pinned():
    data=report()
    assert check(data,'fixed')[0]
    assert not check(data,'another')[0]
    for state in ['QUEUED','RUNNING','CANCELLED','ERROR']:
        modified=copy.deepcopy(data); modified['run']['status']=state
        assert not check(modified)[0]
    data['run']['results']*=2
    assert not check(data)[0]


def test_gate_requires_review_and_cannot_override_failure():
    data=report(); row=data['run']['results'][0]
    row['scores']=[{'status':'NEEDS_REVIEW'}]
    assert not check(data)[0]
    row['reviews']=[{'decision':'PASS','reason':'人工已核对合成契约'}]
    assert check(data)[0]
    row['scores'].append({'status':'FAIL'})
    assert not check(data)[0]


def test_site_recheck_pins_full_roster_and_official_inputs():
    site = 'data'
    roster = check_site_gate.roster(site)
    templates = check_site_gate.templates(site)
    caps = {'service_profile':site, 'evaluator_hash':'test-evaluator',
            'suites':[{'suite':suite,'configured_cases':len(template['cases'])}
                      for suite,template in templates.items()]}
    previous = {'schema_version':check_site_gate.SCHEMA,'site':site,'project':'default',
                'evaluator_hash':caps['evaluator_hash'],'suites':[]}
    reports = {}
    for suite, adapter in roster.items():
        identifier = str(uuid4())
        expected = templates[suite]
        previous['suites'].append({'suite':suite,'run_id':identifier,'dataset_id':suite,'target_id':suite})
        cases = expected['cases']
        reports[f'runs/{identifier}/report'] = {'run': {
            'id':identifier,'status':'COMPLETED','spec':{
                'target_id':suite,'dataset_id':suite,'dataset':copy.deepcopy(expected),
                'target':{'adapter':adapter,'mode':'correct'},'repetitions':1,
                'evaluator_hash':caps['evaluator_hash']},
            'results':[{'case_id':case['id'],'repetition':0,'status':'PASS','scores':[{'status':'PASS'}]}
                       for case in cases],
            'summary':{'gate':'PASS','completed':len(cases),'total':len(cases)}}}

    def read_only(path):
        return caps if path=='capabilities' else reports[path]

    assert check_site_gate.evaluate(read_only,site,'default',1,previous)['allowed']
    incomplete = copy.deepcopy(previous)
    incomplete['suites'].pop()
    assert not check_site_gate.evaluate(read_only,site,'default',1,incomplete)['allowed']
    replaced = next(iter(reports.values()))['run']
    replaced['spec']['dataset']['cases'][0]['expected'] = 'modified without changing count'
    assert not check_site_gate.evaluate(read_only,site,'default',1,previous)['allowed']
