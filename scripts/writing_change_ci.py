"""Evaluate a clean writing-site checkout against an explicitly frozen commit range."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.check_writing_release import check

COMMON = {'tests/test_writing_metrics.py', 'tests/test_writing_release.py'}
SUITES = {
    'retrieval': {'tests/test_retrieval_experiment.py','tests/test_numeric_citations.py'},
    'workflow': {'tests/test_writing_fullflow.py','tests/test_writing_loop.py','tests/test_regression_flow.py','tests/test_metric_registry.py'},
    'telemetry': {'tests/test_writing_event_receiver.py','tests/test_writing_producer_http.py'},
    'interface': {'tests/test_browser_journey_loop.py'},
    'release': {'tests/test_writing_owner_preflight.py','tests/test_writing_release_drill.py'},
}
SITE = Path('E:/AI/codex/writing-site')


def select(paths):
    if not paths:
        raise ValueError('empty_changes')
    selected = set(COMMON)
    for name in paths:
        if (not name or '\\' in name or ':' in name or name.startswith('/') or
                any(p in ('','.','..') for p in name.split('/'))):
            raise ValueError('invalid_changed_path')
        lower = name.lower()
        if lower.startswith(('web/','public/')):
            kinds = ['interface']
        elif lower.startswith(('deploy/linux/','.github/workflows/','scripts/security/')):
            kinds = ['release']
        elif lower.startswith('src/') or lower in ('server.mjs','tenant-server.mjs'):
            kinds = ['workflow','telemetry']
            if any(term in lower for term in ('retriev','knowledge','citation','evidence','reference')):
                kinds.append('retrieval')
            if any(term in lower for term in ('runtime','server','core','team')):
                kinds.extend(SUITES)
        elif lower in ('package.json','package-lock.json') or lower.startswith('tests/'):
            kinds = list(SUITES)
        else:
            raise ValueError('unclassified_changed_path:' + name)
        for kind in kinds:
            selected.update(SUITES[kind])
    return sorted(selected)


def git(site, *args):
    return subprocess.check_output(['git','-C',str(site),*args], timeout=90)


def run(base, head, report, bundle=None):
    receipt = {'schema':'writing-change-ci-v1','base':base,'candidate':head,'status':'BLOCKED',
               'real_model_calls':0,'deployment_authorized':False}
    try:
        if not all(re.fullmatch('[0-9a-f]{40}', v) for v in (base,head)):
            raise ValueError('full_git_commit_ids_required')
        def verify_checkout():
            if git(SITE,'rev-parse','HEAD').decode().strip()!=head or git(SITE,'status','--porcelain','-z'):
                raise ValueError('candidate_checkout_mismatch_or_dirty')
        verify_checkout()
        git(SITE,'merge-base','--is-ancestor',base,head)
        names = git(SITE,'diff','--no-renames','--name-only','-z',base,head)
        receipt['paths'] = [p.decode('utf-8') for p in names.split(b'\0') if p]
        receipt['suites'] = suites = select(receipt['paths'])
        receipt['suite_hashes'] = {s:hashlib.sha256((ROOT/s).read_bytes()).hexdigest() for s in suites}
        command = [sys.executable,'-m','pytest','-q','-p','no:cacheprovider','--basetemp',
                   str(ROOT/'work'/('ci-'+uuid4().hex)),*suites,'-r','s']
        result = subprocess.run(command,cwd=ROOT,capture_output=True,timeout=1800)
        receipt['exit_code'] = result.returncode
        receipt['pytest_summary'] = result.stdout.decode(errors='replace')[-1800:]
        if result.returncode or re.search(rb'\b\d+ skipped\b',result.stdout):
            raise ValueError('required_tests_failed_or_skipped')
        verify_checkout()
        receipt['status']='OFFLINE_CHECKS_PASSED'
        if bundle:
            policy_file = ROOT/'infra/writing-release-policy.v2.json'
            data = bundle.read_bytes()
            evidence = json.loads(data)
            if evidence['candidate']['version']!=head or evidence['baseline']['version']!=base:
                raise ValueError('release_comparison_version_mismatch')
            snapshot = Path(evidence['candidate']['root']).resolve()
            if not snapshot.is_dir() or snapshot == SITE.resolve():
                raise ValueError('separate_frozen_candidate_required')
            manifest = git(SITE,'ls-tree','-r','-z',head)
            tracked = {}
            for item in manifest.split(b'\0'):
                if not item: continue
                meta, name = item.split(b'\t',1)
                mode, kind, blob = meta.split()
                if kind!=b'blob' or mode not in (b'100644', b'100755'):
                    raise ValueError('unsupported_candidate_tree_entry')
                tracked[name.decode()] = blob.decode()
            files = {p.relative_to(snapshot).as_posix():p for p in snapshot.rglob('*') if p.is_file()}
            if files.keys()!=tracked.keys():
                raise ValueError('frozen_candidate_tree_mismatch')
            for name,p in files.items():
                content = p.read_bytes()
                blob_id = hashlib.sha1(b'blob ' + str(len(content)).encode() + b'\0' + content).hexdigest()
                if p.is_symlink() or blob_id!=tracked[name]:
                    raise ValueError('frozen_candidate_content_mismatch')
            receipt['gate'] = check(evidence,json.loads(policy_file.read_bytes()),bundle.parent)
            receipt['bundle_sha256']=hashlib.sha256(data).hexdigest()
            if not receipt['gate']['allowed']:
                raise ValueError('release_preflight_blocked')
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as exc:
        receipt.update(status='BLOCKED',reason=str(exc))
    with report.open('x',encoding='utf-8') as stream:
        json.dump(receipt,stream,ensure_ascii=False,indent=2)
    return receipt


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for arg in ('base','head'):
        parser.add_argument('--'+arg,required=True)
    parser.add_argument('--bundle',type=Path)
    args=parser.parse_args()
    report=ROOT/'reports'/('writing-change-ci-'+uuid4().hex+'.json')
    outcome=run(args.base,args.head,report,args.bundle)
    print(report, outcome['status'])
    raise SystemExit(outcome['status']=='BLOCKED')
