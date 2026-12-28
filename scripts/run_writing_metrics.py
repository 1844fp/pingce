"""Compare authorized task records offline; reports are immutable local artifacts."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
import uuid
from decimal import Decimal

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from apps.api import writing_metrics
from apps.api.writing_metrics import aggregate_metrics


def run_suite(version):
    document=json.loads((ROOT/'benchmarks/yanxu/writing_metrics_cases.v1.json').read_text(encoding='utf-8'))
    if version not in ('baseline','candidate','missing_evidence'):
        raise ValueError('unknown synthetic fixture version')
    return document[version]


def compare_versions(document):
    baseline, candidate = document['baseline'], document['candidate']
    if not baseline.get('version') or not candidate.get('version') or baseline['version'] == candidate['version']:
        raise ValueError('distinct version identities required')
    for key in ('dataset_version', 'reference', 'policy', 'evidence_mode'):
        if key not in baseline or baseline[key] != candidate.get(key):
            raise ValueError('incompatible comparison: ' + key)
    def tasks(version):
        return {(r['task_id'], r['task_version']) for r in version['records']}
    if not tasks(baseline) or tasks(baseline) != tasks(candidate):
        raise ValueError('same nonempty task cohort required')
    def references(version):
        return {(r['task_id'],r['task_version']): r['rag'].get('qrels') if isinstance(r.get('rag'),dict) else None for r in version['records']}
    before_refs, after_refs = references(baseline), references(candidate)
    if any(before_refs[k] != after_refs[k] for k in before_refs if before_refs[k] is not None and after_refs[k] is not None):
        raise ValueError('retrieval reference labels changed')
    for version in (baseline, candidate):
        if any(r['evidence_mode'] != version['evidence_mode'] for r in version['records']):
            raise ValueError('mixed evidence layers forbidden')
    before = aggregate_metrics(baseline['records'], baseline['policy'])
    after = aggregate_metrics(candidate['records'], candidate['policy'])
    layer = baseline['evidence_mode']
    changes = {}
    for key, left in before['strata'][layer]['metrics'].items():
        right = after['strata'][layer]['metrics'][key]
        comparable = left['status'] == right['status'] == 'MEASURED' and left['value'] is not None and right['value'] is not None
        delta = Decimal(str(right['value'])) - Decimal(str(left['value'])) if comparable else None
        lower = key in ('p95_latency_ms', 'token_cost_per_task', 'exception_rate')
        outcome = 'NEEDS_REVIEW' if not comparable else 'UNCHANGED' if delta == 0 else 'IMPROVED' if (delta < 0 if lower else delta > 0) else 'REGRESSED'
        changes[key] = {'baseline': left['value'], 'candidate': right['value'], 'delta': str(delta) if key=='token_cost_per_task' and delta is not None else float(delta) if delta is not None else None, 'outcome': outcome}
    def digest(value):
        return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    code_hash=hashlib.sha256(Path(writing_metrics.__file__).read_bytes()+Path(__file__).read_bytes()).hexdigest()
    return {'schema_version': 'writing-metrics-comparison-v1', 'baseline_version': baseline['version'],
            'candidate_version': candidate['version'], 'evidence_mode': layer, 'changes': changes,
            'baseline': before, 'candidate': after, 'real_quality_validated': False,
            'metric_version':writing_metrics.VERSION,'metric_code_sha256':code_hash,
            'reference_sha256':digest(baseline['reference']), 'policy_sha256':digest(baseline['policy']),
            'task_set_sha256':digest(sorted(tasks(baseline))),
            'input_sha256': hashlib.sha256(json.dumps(document, sort_keys=True, ensure_ascii=False).encode()).hexdigest()}


def save_report(report):
    directory = ROOT / 'instances/writing/reports'
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / ('writing-metrics-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + uuid.uuid4().hex + '.json')
    with path.open('x', encoding='utf-8') as file:
        json.dump(report, file, ensure_ascii=False, indent=2, allow_nan=False)
    return path


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('records', type=Path)
    args = parser.parse_args()
    print(save_report(compare_versions(json.loads(args.records.read_text(encoding='utf-8')))))
