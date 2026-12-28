"""Run the owner's published offline release-contract tests against copied source only."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
SITE = Path('E:/AI/codex/writing-site')
CHECKS = ('test_complete_fixture', 'test_release_action_missing_or_tampered_never_runs',
          'test_package_defaults_fail_closed_and_prepare_explicit')


def probe(site, directory):
    directory.mkdir()
    directory = directory.resolve()
    hashes = {}
    for name in ('release_gate.py', 'controlled_release.py', 'package_release.py', 'test_release_gate.py'):
        raw = (site / 'deploy/linux' / name).read_bytes()
        (directory / name).write_bytes(raw)
        hashes[name] = hashlib.sha256(raw).hexdigest()
    # The owner's tests create synthetic source and evidence under TEMP and supply an inert runner.
    env = {k:v for k,v in os.environ.items() if k.upper() in ('SYSTEMROOT','PATH','WINDIR','LANG')}
    env.update(TMP=str(directory), TEMP=str(directory), TMPDIR=str(directory), PYTHONDONTWRITEBYTECODE='1')
    env['USERPROFILE'] = str(directory)
    result = subprocess.run([sys.executable, '-B', '-m', 'unittest', '-v',
                             *('test_release_gate.GateTests.' + t for t in CHECKS)],
                            cwd=directory, env=env, capture_output=True, timeout=30)
    required = subprocess.run([sys.executable, '-B', '-c',
                               'import json,release_gate;print(json.dumps(release_gate.REQUIRED))'],
                              cwd=directory, env=env, capture_output=True, check=True, timeout=10)
    return {'scope':'isolated_owner_contract_tests', 'copied_sources':hashes,
            'tests':list(CHECKS), 'exit_code':result.returncode, 'test_log':result.stderr.decode(errors='replace'),
            'owner_required_record_types':json.loads(required.stdout),
            'real_release_actions':0, 'production_trust_material_read':False}


if __name__ == '__main__':
    slug = uuid.uuid4().hex[:12]
    report = probe(SITE, ROOT / 'work' / ('owner-release-probe-' + slug))
    file = ROOT / 'reports' / ('owner-release-probe-' + slug + '.json')
    file.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(file.name)
    raise SystemExit(report['exit_code'])
