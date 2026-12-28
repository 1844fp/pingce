"""Local release evidence preflight. PASS is not deployment authorization."""
import argparse
import hashlib
import json
from pathlib import Path
from decimal import Decimal, DecimalException
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from scripts.run_writing_metrics import compare_versions


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def workflow_requirements(bundle, stages, artifact, require_verdict=False):
    if not isinstance(stages, list) or not stages or any(type(s) is not str or not s.strip() for s in stages) or len(set(stages)) != len(stages):
        raise ValueError('invalid_required_stages')
    if 'workflow_evidence' not in bundle:
        return ['missing_workflow_evidence']
    evidence = artifact(bundle['workflow_evidence'])
    if (not isinstance(evidence, dict) or not isinstance(evidence.get('stages'), dict)
            or not isinstance(evidence.get('calibration'), dict)
            or any(not isinstance(group, dict) for group in evidence['stages'].values())):
        raise ValueError('invalid_workflow_evidence')
    expected = {v: bundle[v]['manifest']['sha256'] for v in ('baseline', 'candidate')}
    if evidence['manifests'] != expected or evidence['metrics_sha256'] != bundle['metrics']['sha256']:
        raise ValueError('workflow_evidence_binding_mismatch')
    missing = []
    for stage in stages:
        for version in expected:
            descriptor = evidence['stages'].get(stage, {}).get(version)
            if not descriptor:
                missing.append(f'missing_stage:{stage}:{version}')
                continue
            result = artifact(descriptor)
            if (result['stage'] != stage or result['manifest_sha256'] != expected[version]
                    or result['evidence_mode'] != 'real' or result['accepted'] is not True):
                raise ValueError(f'invalid_stage_evidence:{stage}:{version}')
        descriptor = evidence['calibration'].get(stage)
        if not descriptor:
            missing.append('missing_calibration:' + stage)
            continue
        review = artifact(descriptor)
        labels = review['reviewer_labels']
        if (review['stage'] != stage or review['metrics_sha256'] != bundle['metrics']['sha256']
                or not isinstance(labels, dict) or len(labels) < 2
                or len({key.strip().casefold() for key in labels}) != len(labels)
                or any(not key.strip() or type(label) is not str or not label.strip() for key, label in labels.items())):
            raise ValueError('invalid_calibration:' + stage)
        adjudication = review.get('adjudication')
        if len(set(labels.values())) > 1 and (not isinstance(adjudication, str) or not adjudication.strip()):
            missing.append('unresolved_calibration:' + stage)
        if require_verdict:
            verdict = review.get('final_verdict')
            if verdict == 'FAIL':
                raise ValueError('calibration_rejected:' + stage)
            if verdict != 'PASS':
                missing.append('calibration_verdict_required:' + stage)
    return missing


def validate_policy(policy):
    if not isinstance(policy,dict):raise ValueError('invalid_policy')
    if policy.get('version') == 'writing-release-policy-v2':
        stages = policy.get('required_stages')
        expected = {'planning','retrieval','valuation','drafting','review','revision','delivery'}
        if not isinstance(stages,list) or not all(isinstance(s,str) for s in stages) or set(stages)!=expected or len(stages)!=len(expected):
            raise ValueError('incomplete_v2_stage_policy')
    samples=policy.get('min_samples',1)
    if type(samples) is not int or samples<1:raise ValueError('invalid_min_samples')
    for key in ('required_tests','target_metrics'):
        values=policy.get(key)
        if not isinstance(values,list) or not values or any(not isinstance(v,str) or not v.strip() for v in values):
            raise ValueError('invalid_policy_requirements:'+key)
        if len(values)!=len(set(values)):raise ValueError('duplicate_policy_requirements:'+key)
    metrics=policy.get('metrics')
    if not isinstance(metrics,dict) or not metrics or not set(policy['target_metrics']).issubset(metrics):
        raise ValueError('invalid_policy_targets')
    for name,rule in metrics.items():
        if not isinstance(name,str) or not name or not isinstance(rule,dict) or rule.get('direction') not in ('higher','lower'):
            raise ValueError('invalid_metric_direction')
        if set(rule)-{'direction','min','max'}:raise ValueError('unknown_metric_rule_field:'+name)
        limits={}
        for key in ('min','max'):
            if key not in rule:continue
            value=rule[key]
            if type(value) not in (int,float,str):raise ValueError('invalid_metric_threshold:'+name)
            value=Decimal(str(value))
            if not value.is_finite():raise ValueError('invalid_metric_threshold:'+name)
            limits[key]=value
        if 'min' in limits and 'max' in limits and limits['min']>limits['max']:
            raise ValueError('inverted_metric_thresholds:'+name)


def check(bundle,policy,base):
    failures=[];missing=[]
    def artifact(item):
        p=(Path(base)/item['path']).resolve()
        if not p.is_relative_to(Path(base).resolve()) or sha(p)!=item['sha256']:raise ValueError('artifact_hash_mismatch')
        return json.loads(p.read_bytes())
    try:
        validate_policy(policy)
        if policy.get('version') == 'writing-release-policy-v2' or 'required_stages' in policy:
            missing.extend(workflow_requirements(bundle, policy['required_stages'], artifact,
                                                 require_verdict=policy.get('version')=='writing-release-policy-v2'))
        document=artifact(bundle['metrics'])
        comparison=compare_versions(document)
        if comparison['evidence_mode']!='real':failures.append('real_evidence_required')
        for version in ('baseline','candidate'):
            descriptor=bundle[version]
            manifest=artifact(descriptor['manifest'])
            root=Path(descriptor['root']).resolve()
            if not manifest.get('files'):raise ValueError('empty_source_manifest')
            actual={p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_file()}
            if actual!=set(manifest['files']):raise ValueError('source_membership_mismatch')
            for name,digest in manifest['files'].items():
                p=(root/name).resolve()
                if not p.is_relative_to(root) or sha(p)!=digest:raise ValueError('source_hash_mismatch')
            if descriptor['version']!=document[version]['version']:raise ValueError('version_binding_mismatch')
        tests=artifact(bundle['tests'])
        if tests.get('candidate_manifest_sha256')!=bundle['candidate']['manifest']['sha256']:failures.append('test_version_mismatch')
        expected=policy['required_tests']
        if not expected or set(tests.get('results',{}))!=set(expected) or any(tests['results'][k]!='PASS' for k in expected):failures.append('required_tests_incomplete')
        if bundle.get('review',{}).get('status')!='APPROVED' or not bundle.get('review',{}).get('evidence'):missing.append('independent_source_review_required')
        changed=[]
        for metric,rule in policy['metrics'].items():
            pair=comparison['changes'].get(metric)
            measurements=[comparison[v]['strata'][comparison['evidence_mode']]['metrics'].get(metric,{}) for v in ('baseline','candidate')]
            if not pair or pair['baseline'] is None or pair['candidate'] is None or any(m.get('status')!='MEASURED' or m.get('eligible_count',0)<policy.get('min_samples',1) or m.get('missing_count',0)>0 for m in measurements):
                missing.append('missing_metric:'+metric);continue
            old,new=Decimal(str(pair['baseline'])),Decimal(str(pair['candidate']))
            if not old.is_finite() or not new.is_finite():raise ValueError('nonfinite_metric')
            delta=new-old;lower=rule['direction']=='lower'
            if (delta>0 if lower else delta<0):failures.append('regression:'+metric)
            if 'max' in rule and new>Decimal(str(rule['max'])):failures.append('budget_or_slo:'+metric)
            if 'min' in rule and new<Decimal(str(rule['min'])):failures.append('quality_floor:'+metric)
            if metric in policy['target_metrics'] and (delta<0 if lower else delta>0):changed.append(metric)
        if not changed:missing.append('no_measured_target_improvement')
    except (KeyError,TypeError,ValueError,OSError,DecimalException) as exc:failures.append(str(exc))
    gate='FAIL' if failures else 'NEEDS_REVIEW' if missing else 'PASS'
    return {'gate':gate,'allowed':gate=='PASS','failures':failures,'missing':missing,
            'limits':'本地证据预检；声明来源需独立核验，未接入业务强制发布入口，不执行部署'}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bundle',type=Path,required=True)
    parser.add_argument('--policy',type=Path,default=ROOT/'infra/writing-release-policy.v2.json')
    args=parser.parse_args()
    try:result=check(json.loads(args.bundle.read_bytes()),json.loads(args.policy.read_bytes()),args.bundle.parent)
    except Exception as exc:result={'gate':'FAIL','allowed':False,'failures':[type(exc).__name__]}
    print(json.dumps(result,ensure_ascii=False))
    raise SystemExit(0 if result['allowed'] else 1)
