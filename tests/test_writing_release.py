import json
import pytest
from copy import deepcopy
from scripts.check_writing_release import check,sha
from scripts.run_writing_metrics import run_suite

def bundle(tmp_path):
    def put(name,data):
        p=tmp_path/name;p.write_text(json.dumps(data),encoding='utf-8');return {'path':name,'sha256':sha(p)}
    document={'baseline':run_suite('baseline'),'candidate':run_suite('candidate')}
    # Test-only attestation fixture; never actual release evidence.
    for v in document.values():
        v['evidence_mode']='real'
        for r in v['records']:r['evidence_mode']='real'
    b={'metrics':put('metrics.json',document),'review':{'status':'APPROVED','evidence':'TEST ONLY'}}
    for v in document:
        root=tmp_path/v;root.mkdir();(root/'source').write_text(v)
        b[v]={'root':str(root),'version':document[v]['version'],'manifest':put(v+'.json',{'files':{'source':sha(root/'source')}})}
    b['tests']=put('tests.json',{'candidate_manifest_sha256':b['candidate']['manifest']['sha256'],'results':{'unit':'PASS'}})
    policy={'required_tests':['unit'],'target_metrics':['answer_accuracy'],'metrics':{'answer_accuracy':{'direction':'higher','min':.9},'p95_latency_ms':{'direction':'lower','max':1000}}}
    return b,policy,document,put

def test_positive_is_test_only_and_hash_drift_fails(tmp_path):
    b,p,d,put=bundle(tmp_path)
    assert check(b,p,tmp_path)['gate']=='PASS'
    (tmp_path/'candidate/source').write_text('changed')
    assert check(b,p,tmp_path)['gate']=='FAIL'

def test_synthetic_missing_and_regression_fail_closed(tmp_path):
    b,p,d,put=bundle(tmp_path)
    b['review']={}
    assert check(b,p,tmp_path)['gate']=='NEEDS_REVIEW'
    for v in d.values():
        v['evidence_mode']='synthetic'
        for r in v['records']:r['evidence_mode']='synthetic'
    b['metrics']=put('metrics.json',d)
    assert check(b,p,tmp_path)['gate']=='FAIL'


@pytest.mark.parametrize('value',[0,-1,True,1.5,'1'])
def test_invalid_sample_requirement_cannot_pass(tmp_path,value):
    b,p,_,_=bundle(tmp_path);p['min_samples']=value
    result=check(b,p,tmp_path)
    assert result['gate']=='FAIL' and result['allowed'] is False


@pytest.mark.parametrize('value',['NaN','Infinity','bad',True,None])
def test_invalid_numeric_threshold_is_fail_closed(tmp_path,value):
    b,p,_,_=bundle(tmp_path);p['metrics']['p95_latency_ms']['max']=value
    assert check(b,p,tmp_path)['gate']=='FAIL'


@pytest.mark.parametrize('field',['required_tests','target_metrics'])
def test_repeated_requirements_rejected(tmp_path,field):
    b,p,_,_=bundle(tmp_path);p[field]*=2
    assert check(b,p,tmp_path)['gate']=='FAIL'


def test_inverted_thresholds_rejected(tmp_path):
    b,p,_,_=bundle(tmp_path);p['metrics']['answer_accuracy'].update(min=.95,max=.9)
    assert check(b,p,tmp_path)['gate']=='FAIL'


def test_workflow_evidence_requires_both_versions_and_calibration(tmp_path):
    b, p, _, put = bundle(tmp_path)
    p['required_stages'] = ['drafting']
    assert check(b, p, tmp_path)['gate'] == 'NEEDS_REVIEW'
    manifests = {v: b[v]['manifest']['sha256'] for v in ('baseline', 'candidate')}
    stages = {'drafting': {}}
    evidence = dict(manifests=manifests, metrics_sha256=b['metrics']['sha256'],
                    stages=stages, calibration={})

    def verify():
        b['workflow_evidence'] = put('workflow.json', evidence)
        return check(b, p, tmp_path)

    for version, digest in manifests.items():
        stages['drafting'][version] = put(version + '-draft.json', {
            'stage': 'drafting', 'manifest_sha256': digest, 'accepted': True, 'evidence_mode': 'real'})
    assert verify()['missing'] == ['missing_calibration:drafting']
    labels = dict(stage='drafting', metrics_sha256=b['metrics']['sha256'],
                  reviewer_labels={'r1':'good', 'r2':'bad'})
    evidence['calibration']['drafting'] = put('labels.json', labels)
    assert verify()['missing'] == ['unresolved_calibration:drafting']
    labels['adjudication'] = 'verified page against source'
    evidence['calibration']['drafting'] = put('labels.json', labels)
    assert verify()['gate'] == 'PASS'
    del stages['drafting']['baseline']
    assert verify()['missing'] == ['missing_stage:drafting:baseline']
    evidence['metrics_sha256'] = ''
    assert verify()['gate'] == 'FAIL'


def test_misspelled_budget_threshold_does_not_disable_limit(tmp_path):
    b,p,_,_=bundle(tmp_path)
    p['metrics']['p95_latency_ms']={'direction':'lower','maxium':0}
    assert check(b,p,tmp_path)['gate']=='FAIL'


def test_v2_rejects_partial_stage_policy_and_unapproved_calibration(tmp_path):
    from scripts.check_writing_release import workflow_requirements
    b,p,_,_=bundle(tmp_path)
    p.update(version='writing-release-policy-v2',required_stages=['drafting'])
    assert 'incomplete_v2_stage_policy' in check(b,p,tmp_path)['failures']
    manifests={v:b[v]['manifest']['sha256'] for v in ('baseline','candidate')}
    stage={v:dict(stage='drafting',manifest_sha256=d,evidence_mode='real',accepted=True) for v,d in manifests.items()}
    review=dict(stage='drafting',metrics_sha256=b['metrics']['sha256'],reviewer_labels={'one':'A','two':'A'})
    b['workflow_evidence']=dict(manifests=manifests,metrics_sha256=b['metrics']['sha256'],
                                stages={'drafting':stage},calibration={'drafting':review})
    def run():
        return workflow_requirements(b,['drafting'],lambda row:row,require_verdict=True)
    assert run()==['calibration_verdict_required:drafting']
    review['final_verdict']='FAIL'
    with pytest.raises(ValueError,match='calibration_rejected'):
        run()
    review['final_verdict']='PASS'
    assert run()==[]
