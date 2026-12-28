from copy import deepcopy
from apps.api import main, capabilities


def test_dynamic_suites_and_current_manifest(monkeypatch):
    monkeypatch.setattr(capabilities, 'profile', lambda: 'writing')
    monkeypatch.setattr(main, 'evaluator_hash', lambda: 'current')
    body=main.Dataset.model_validate(main.writing_template('agents')).model_dump()
    record={'id':'run','status':'COMPLETED','summary':{'gate':'NEEDS_REVIEW','completed':1,'total':1},
            'results':[], 'spec':{'dataset':body,'evaluator_hash':'current',
            'target':{'name':'test','revision':'v1','adapter':'yanxu-agent-offline','mode':'correct','manifest':{'v':1}}}}
    monkeypatch.setattr(main,'runs',lambda project:[record])
    monkeypatch.setattr(main,'target_body',lambda target:{'manifest':{'v':1}})
    suites={s['suite']:s for s in capabilities.inspect('default')['suites']}
    assert 'observed-workflow' in suites
    assert suites['agents']['current_evidence']['run_id']=='run'
    assert not suites['agents']['real_quality_validated']
    monkeypatch.setattr(main,'target_body',lambda target:{'manifest':{'v':2}})
    assert next(s for s in capabilities.inspect('default')['suites'] if s['suite']=='agents')['current_evidence'] is None
    def missing(target):raise OSError('missing source')
    monkeypatch.setattr(main,'target_body',missing)
    agent=next(s for s in capabilities.inspect('default')['suites'] if s['suite']=='agents')
    assert agent['source_status']=='unavailable' and agent['current_evidence'] is None
    assert agent['evidence_status']=='source_unavailable'


def test_data_profile_excludes_dynamic_writing(monkeypatch):
    monkeypatch.setattr(capabilities,'profile',lambda:'data')
    monkeypatch.setattr(main,'runs',lambda project:[])
    assert all(s['suite'].startswith('data') for s in capabilities.inspect('default')['suites'])


def test_no_execution_and_broken_template(monkeypatch):
    monkeypatch.setattr(capabilities,'profile',lambda:'writing')
    monkeypatch.setattr(main,'runs',lambda project:[])
    suites=capabilities.inspect('default')['suites']
    assert all(s['evidence_status']=='no_execution' and s['source_status']=='not_checked' for s in suites)
    def broken(suite):raise ValueError('private path must not leak')
    monkeypatch.setattr(main,'writing_template',broken)
    suites=capabilities.inspect('default')['suites']
    assert next(s for s in suites if s['suite']=='agents')['evidence_status']=='source_unavailable'
    assert 'private path' not in str(suites)
