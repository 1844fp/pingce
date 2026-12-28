"""Run fixed DataHub scenarios in an isolated local process."""
import hashlib
from contextlib import nullcontext
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from integrations.data_platform.adapter import BUSINESS, ROOT

RUNNER = Path(__file__).with_name('http_runner.py')
EVIDENCE_REVISION = 'prepared-data-evidence-v1'
ANNUAL = Path('work/public-company/msft-2016-2025')
MODEL = Path('work/model-cache/minilm')


def evidence_files(operation):
    files = []
    if operation in (None, 'annual_disclosure'):
        files.extend(ANNUAL / name for name in ('manifest.json', 'facts.json',
                     *(f'ar{year}.html' for year in range(2016, 2026))))
    if operation not in (None, 'hybrid_retrieval'):
        return sorted(files)
    model = BUSINESS / MODEL
    manifest = model / 'manifest.json'
    metadata = json.loads(manifest.read_bytes())
    names = metadata.get('files') if isinstance(metadata, dict) else None
    if not isinstance(names, dict) or not names:
        raise ValueError('Invalid local model manifest')
    for name in names:
        path = model / name
        if not path.resolve().is_relative_to(model.resolve()) or path.is_symlink():
            raise ValueError('Unexpected local model path')
        files.append(path.relative_to(BUSINESS))
    return sorted([*files, MODEL / 'manifest.json'])


def evidence_hashes(staging=None, operation=None):
    files = {}
    for relative in evidence_files(operation):
        path = BUSINESS / relative
        if staging is not None:
            destination = staging / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, destination)
            path = destination
        with path.open('rb') as stream:
            files[relative.as_posix()] = hashlib.file_digest(stream, 'sha256').hexdigest()
    return files


def sources():
    python = (path for directory in ('backend', 'agents', 'data_platform', 'mcp_servers')
              for path in (BUSINESS / directory).rglob('*.py')
              if not path.is_symlink() and 'tests' not in path.parts)
    migrations = BUSINESS / 'data_platform/migrations'
    return sorted([*python, *migrations.glob('*.sql'), BUSINESS / 'data_platform/production_identity.sql',
                   BUSINESS / 'infrastructure/briefing_supervisor.py',
                   BUSINESS / 'knowledge_base/definitions.json'])


def get_manifest(staging=None, evidence=False):
    paths = sources()
    if BUSINESS / 'backend/app.py' not in paths:
        raise ValueError('DataHub backend source unavailable')
    files = {}
    for path in paths:
        relative = path.relative_to(BUSINESS)
        content = path.read_bytes()
        files[relative.as_posix()] = hashlib.sha256(content).hexdigest()
        if staging is not None:
            destination = staging / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(content)
    for path in (Path(__file__), RUNNER, *(RUNNER.with_name(name) for name in
                 ('http_workbench.py', 'http_warehouse.py', 'warehouse_runtime.py',
                  'http_finance_quality.py', 'http_evidence.py', 'http_orchestration.py',
                  'http_finance_followup.py', 'http_supervision.py'))):
        files['evaluation/' + path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    manifest = {'version': 'datahub-http-v1', 'files': files}
    if evidence:
        manifest['evidence_files'] = evidence_hashes()
    return manifest


def execute(case, spec):
    from integrations.data_platform.warehouse_runtime import warehouse

    work = ROOT / 'instances/data/work'
    work.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='native-http-', dir=work) as temporary:
        staging = Path(temporary)
        manifest = get_manifest(staging)
        frozen = spec['target']['manifest']
        if {key: value for key, value in frozen.items() if key != 'evidence_files'} != manifest:
            raise ValueError('DataHub source drift; publish a new preparation')
        env = {key: value for key, value in os.environ.items()
               if key.upper() in {'SYSTEMROOT', 'WINDIR', 'PATH'}}
        env.update(TMP=temporary, TEMP=temporary, PYTHONIOENCODING='utf-8',
                   FINAGENT_AUTH_MODE='users')
        operation = case['input'].get('operation') if isinstance(case['input'], dict) else None
        if operation == 'briefing_supervisor' and spec['timeout_seconds'] < 55:
            raise ValueError('Briefing supervisor needs at least 55 seconds for process cleanup')
        if operation in ('annual_disclosure', 'hybrid_retrieval'):
            actual = evidence_hashes(staging, operation)
            prefix = (ANNUAL if operation == 'annual_disclosure' else MODEL).as_posix() + '/'
            expected = {key: value for key, value in frozen.get('evidence_files', {}).items()
                        if key.startswith(prefix)}
            if not actual or actual != expected:
                raise ValueError('DataHub evidence snapshot drift; publish a new preparation')
        env.update(HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1', HF_HOME=str(staging / 'hf'),
                   TOKENIZERS_PARALLELISM='false', OMP_NUM_THREADS='2', MKL_NUM_THREADS='2')
        runtime = warehouse(staging, BUSINESS, env) if operation == 'warehouse_publish' else nullcontext(None)
        with runtime as dsn:
            if dsn:
                env['FINAGENT_WAREHOUSE_URL'] = dsn
            result = subprocess.run(
                [sys.executable, '-B', str(RUNNER), temporary, str(BUSINESS / 'work/runtime')],
                cwd=staging, env=env, input=json.dumps(case['input']), capture_output=True,
                text=True, encoding='utf-8', timeout=spec['timeout_seconds'])
        if result.returncode:
            raise ValueError('DataHub isolated HTTP setup or transport failed')
        return json.loads(result.stdout)
