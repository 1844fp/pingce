from copy import deepcopy
from apps.api.agent_optimization import compare_optimization


def run(status='PASS'):
    return {'id':'r','status':'COMPLETED','spec':{'dataset':{'cases':[{'id':'c','input':{'agent_id':'writing','task_id':'draft'}}]},'repetitions':1,'evaluator_version':'v','evaluator_hash':'h'},'results':[{'case_id':'c','repetition':0,'status':status,'output':{'text':'evidence'},'scores':[{'metric':'quality','status':status}]}]}


def test_valid_paired_improvement_and_no_mutation():
    a,b=run('FAIL'),run()
    original=deepcopy(a)
    result=compare_optimization(a,b)
    assert result['gate']=='PASS' and result['validated_improvement']
    assert a==original


def test_incomplete_drift_duplicate_and_synthetic_never_pass():
    for mutate in [lambda r:r['results'].clear(), lambda r:r['results'].append(deepcopy(r['results'][0])), lambda r:r['spec'].update(evaluator_hash='changed'), lambda r:r['results'][0]['output'].update(evidence_mode='synthetic'),lambda r:r['results'][0].update(error_type='TARGET_ERROR')]:
        candidate=run();mutate(candidate)
        assert compare_optimization(run('FAIL'),candidate)['gate']!='PASS'


def test_regression_and_missing_metric():
    assert compare_optimization(run(),run('FAIL'))['gate']=='FAIL'
    candidate=run();candidate['results'][0]['scores']=[]
    assert compare_optimization(run(),candidate)['gate']=='NEEDS_REVIEW'


def test_legacy_scalar_input_is_unattributed():
    a,b=run('FAIL'),run()
    for r in (a,b):
        r['spec']['dataset']['cases'][0]['input']='legacy text'
    result=compare_optimization(a,b)
    assert result['gate']=='NEEDS_REVIEW'
    assert result['agents'][0]['agent_id']=='unattributed'


def test_known_offline_adapters_cannot_validate_real_improvement():
    for adapter in ('yanxu-local','yanxu-workflow','yanxu-lifecycle','yanxu-boundaries',
                    'yanxu-knowledge','yanxu-browser','data-platform-local'):
        candidate=run()
        candidate['spec']['target']={'adapter':adapter}
        result=compare_optimization(run('FAIL'),candidate)
        assert result['gate']=='NEEDS_REVIEW'
        assert not result['validated_improvement']
