"""Static deployment and mocked smoke review; never starts containers."""
import hashlib
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
import sys

ROOT=Path(__file__).resolve().parents[1]


def load(path,name):
    spec=importlib.util.spec_from_file_location(name,ROOT/path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


def test_compose_loopback_project_storage_and_verified_source():
    import yaml
    directory=ROOT/'infra/langfuse'
    lock=json.loads((directory/'source-lock.json').read_text())
    assert hashlib.sha256((directory/'compose.upstream.yaml').read_bytes()).hexdigest()==lock['sha256']
    assert lock['server_version']=='4.59.0' and lock['sdk_version'].startswith('5.')
    assert lock['runtime_verified'] is False
    services=yaml.safe_load((directory/'compose.local.yaml').read_text())['services']
    for name,service in services.items():
        assert ':latest' not in service['image']
        assert all(port.startswith('127.0.0.1:') for port in service.get('ports',[]))
        for mount in service.get('volumes',[]):
            source=mount.split(':')[0]
            assert source.startswith('./data/')
            assert (directory/source).resolve().is_relative_to(ROOT)
    for name in ('langfuse-web','langfuse-worker'):
        env=services[name]['environment']
        for key in ('DATABASE_URL','SALT','ENCRYPTION_KEY','CLICKHOUSE_PASSWORD','REDIS_AUTH'):
            assert ':?required}' in env[key]
        assert env.get('AWS_SECRET_ACCESS_KEY')!='${MINIO_ROOT_PASSWORD:?required}'


def setup_smoke(monkeypatch,found=False,shutdown_error=False):
    module=load('scripts/smoke_langfuse_local.py','smoke_deployment_test')
    monkeypatch.setattr(module,'config_status',lambda:{'status':'READY_UNVERIFIED'})
    monkeypatch.setattr(module,'_configuration',lambda:('writing',{'BASE_URL':'http://127.0.0.1:3300','PUBLIC_KEY':'pk-test','SECRET_KEY':'sk-test'}))
    monkeypatch.setattr(module.time,'sleep',lambda value:None)
    calls=[]
    class Fake:
        def __init__(self,**kwargs):
            calls.append('construct')
            self.api=SimpleNamespace(observations=SimpleNamespace(get_many=lambda **kwargs:SimpleNamespace(data=[SimpleNamespace(id='obs')] if found else [])))
        def start_as_current_observation(self,**kwargs):return self
        def __enter__(self):return SimpleNamespace(trace_id='trace',id='obs')
        def __exit__(self,*args):pass
        def flush(self):calls.append('flush')
        def shutdown(self):
            if shutdown_error:raise RuntimeError('secret-detail')
    monkeypatch.setitem(sys.modules,'langfuse',SimpleNamespace(Langfuse=Fake))
    return module,calls


def test_smoke_default_never_constructs_sdk(monkeypatch):
    module,calls=setup_smoke(monkeypatch)
    assert module.smoke()['status']=='NOT_EXECUTED'
    assert calls==[]


def test_smoke_submission_is_not_readback(monkeypatch):
    module,_=setup_smoke(monkeypatch)
    result=module.smoke(True)
    assert result['status']=='SUBMITTED_READBACK_PENDING'
    assert result['readback_verified'] is False


def test_smoke_matches_observation_and_shutdown_cannot_override(monkeypatch):
    module,_=setup_smoke(monkeypatch,found=True,shutdown_error=True)
    result=module.smoke(True)
    assert result['readback_verified'] is True
    assert 'secret-detail' not in str(result)
