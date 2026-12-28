from copy import deepcopy
import pytest
from scripts.run_writing_metrics import run_suite, compare_versions


def test_synthetic_comparison_and_missing_evidence():
    result=compare_versions({'baseline':run_suite('baseline'),'candidate':run_suite('candidate')})
    assert result['changes']['answer_accuracy']['outcome']=='IMPROVED'
    assert result['changes']['p95_latency_ms']['outcome']=='IMPROVED'
    assert not result['real_quality_validated']
    result=compare_versions({'baseline':run_suite('baseline'),'candidate':run_suite('missing_evidence')})
    assert result['changes']['answer_accuracy']['outcome']=='NEEDS_REVIEW'


@pytest.mark.parametrize('field',['reference','policy','dataset_version','evidence_mode'])
def test_incompatible_metadata_rejected(field):
    candidate=run_suite('candidate');candidate[field]='changed'
    with pytest.raises(ValueError):compare_versions({'baseline':run_suite('baseline'),'candidate':candidate})


def test_task_cohort_change_rejected():
    candidate=run_suite('candidate');candidate['records'][0]['task_id']='different'
    with pytest.raises(ValueError):compare_versions({'baseline':run_suite('baseline'),'candidate':candidate})


def test_null_rag_and_frozen_algorithm_metadata():
    baseline=run_suite('baseline');candidate=run_suite('candidate')
    baseline['records'][0]['rag']=None
    candidate['records'][0]['rag']=None
    result=compare_versions({'baseline':baseline,'candidate':candidate})
    assert result['changes']['recall_at_k']['outcome']=='NEEDS_REVIEW'
    assert result['changes']['token_cost_per_task']['delta']=='0'
    for key in ('metric_code_sha256','reference_sha256','policy_sha256','task_set_sha256'):
        assert len(result[key])==64
    assert result['metric_version']=='writing-metrics-v1'
