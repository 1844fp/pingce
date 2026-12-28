"""Frozen bridge to actual finance aggregation on synthetic, read-only query snapshots."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import re
import importlib.util

ROOT=Path(__file__).resolve().parents[2]
BUSINESS=Path('E:/Codex/数据中台')
OPERATIONS=('revenue','operating_profit','empty_period','currency_isolation','zero_revenue')


def get_manifest():
    installed=importlib.util.find_spec('sqlalchemy')
    dependency_path=Path(installed.origin) if installed and installed.origin else BUSINESS/'work/runtime/sqlalchemy/__init__.py'
    if not dependency_path.is_file():raise ValueError('Install requirements-data.txt: SQLAlchemy is unavailable')
    paths={'business/backend/app.py':BUSINESS/'backend/app.py',
           'dependency/sqlalchemy/__init__.py':dependency_path,
           'evaluation/adapter.py':Path(__file__),'evaluation/runner.py':Path(__file__).with_name('runner.py')}
    paths.update({'dependency/sqlalchemy/'+path.relative_to(dependency_path.parent).as_posix():path
                  for path in dependency_path.parent.rglob('*.py') if path.is_file()})
    dependency=dependency_path.read_text(encoding='utf-8')
    version=re.search(r'__version__\s*=\s*[\"\x27]([^\"\x27]+)',dependency)
    if not version:raise ValueError('SQLAlchemy dependency version unavailable')
    return {'schema':1,'version':'data-platform-offline-v1','dependencies':{'sqlalchemy':version.group(1)},
            'files':{name:hashlib.sha256(path.read_bytes()).hexdigest() for name,path in paths.items()}}


def execute(case,spec):
    target=spec['target']
    if target.get('adapter')!='data-platform-local' or target.get('mode') not in ('correct','regression'):raise ValueError('unsupported data target')
    value=case.get('input')
    if not isinstance(value,dict) or set(value)!={'operation'} or value['operation'] not in OPERATIONS:raise ValueError('fixed data operations only')
    before=get_manifest()
    if target.get('manifest')!=before:raise ValueError('data platform source drift')
    environment={k:v for k,v in os.environ.items() if k.upper() in ('PATH','SYSTEMROOT','WINDIR','TEMP','TMP','COMSPEC','PATHEXT','USERPROFILE','LOCALAPPDATA')}
    environment['PYTHONDONTWRITEBYTECODE']='1'
    environment['PYTHONIOENCODING']='utf-8'
    result=subprocess.run([sys.executable,'-B',str(Path(__file__).with_name('runner.py'))],
        input=json.dumps(value),text=True,encoding='utf-8',capture_output=True,cwd=ROOT,env=environment,timeout=spec.get('timeout_seconds',15))
    if result.returncode:raise ValueError('isolated finance execution failed: '+result.stderr[-1200:])
    output=json.loads(result.stdout)
    if get_manifest()!=before:raise ValueError('data platform changed during execution')
    if target['mode']=='regression':
        output['metric_version']='injected-regression-not-a-real-business-version'
        output['regression_injected']=True
    return {'output':output,'actions':['read_synthetic_finance_snapshot'],
            'trace':[{'name':'original_metrics','status':'OK','mode':'real_business_function_synthetic_readonly_sqlite','manifest':before}],
            'usage':{'cost':0,'currency':'USD','modelCalls':0}}
