"""Local release drill using inert text files, the current gate and an isolated recovery lane."""
import json
from datetime import datetime, timezone
from pathlib import Path
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.check_writing_release import check, sha
from scripts.run_writing_metrics import run_suite


def freeze(directory, name, data):
    path = directory / name
    with path.open('x', encoding='utf-8') as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)
    return {'path': name, 'sha256': sha(path)}


def activate(target, source, expected, previous):
    if sha(target) != previous or sha(source) != expected:
        raise ValueError('version_binding_mismatch')
    pending = target.with_suffix('.pending')
    with pending.open('xb') as stream:
        stream.write(source.read_bytes())
    if sha(pending) != expected:
        raise ValueError('copy_hash_mismatch')
    pending.replace(target)
    return sha(target)


def rehearse(directory):
    directory.mkdir()
    policy_path = ROOT / 'infra/writing-release-policy.v2.json'
    policy = json.loads(policy_path.read_bytes())
    metrics = {v: run_suite(v) for v in ('baseline', 'candidate')}
    bundle = {'metrics': freeze(directory, 'metrics.json', metrics)}
    artifacts = {}
    hashes = {}
    for version in metrics:
        folder = directory / version
        folder.mkdir()
        source = folder / 'release.txt'
        source.write_text(version + ' isolated drill', encoding='utf-8')
        artifacts[version] = source
        hashes[version] = sha(source)
        bundle[version] = {'root': str(folder.resolve()), 'version': metrics[version]['version'],
                           'manifest': freeze(directory, version + '.json', {'files': {'release.txt': sha(source)}})}
    bundle['tests'] = freeze(directory, 'tests.json', {
        'candidate_manifest_sha256': bundle['candidate']['manifest']['sha256'], 'results': {}})
    decision = check(bundle, policy, directory)
    active = directory / 'release-lane.txt'
    active.write_bytes(artifacts['baseline'].read_bytes())
    if decision['allowed']:
        raise RuntimeError('synthetic evidence unexpectedly passed release gate')
    if sha(active) != hashes['baseline']:
        raise RuntimeError('release lane changed during denied release')

    # Independent failure injection. This lane cannot promote to the release lane.
    canary = directory / 'recovery-lane.txt'
    canary.write_bytes(active.read_bytes())
    deployed = activate(canary, artifacts['candidate'], hashes['candidate'], hashes['baseline'])
    restored = activate(canary, artifacts['baseline'], hashes['baseline'], deployed)
    report = {'schema': 'writing-release-drill-v1', 'created_at': datetime.now(timezone.utc).isoformat(),
              'mode': 'synthetic_isolated_files', 'production_deployments': 0,
              'work_directory': str(directory.resolve()), 'evidence_bundle': freeze(directory, 'bundle.json', bundle),
              'policy_sha256': sha(policy_path), 'gate': decision, 'release_lane_after': sha(active),
              'frozen_content': hashes, 'recovery_lane': [
                  {'action': 'isolated_canary_fault_injection', 'sha256': deployed},
                  {'action': 'rollback_after_injected_fault', 'sha256': restored}],
              'restored_baseline': restored == sha(active) == hashes['baseline']}
    freeze(directory, 'receipt.json', report)
    return report


if __name__ == '__main__':
    suffix = uuid4().hex[:12]
    report = rehearse(ROOT / 'work' / ('writing-release-drill-' + suffix))
    receipt = freeze(ROOT / 'reports', 'writing-release-drill-' + suffix + '.json', report)
    print(receipt['path'])
