from copy import deepcopy
from types import SimpleNamespace
import sys
from apps.api import langfuse_bridge as bridge


def configure(monkeypatch):
    bridge.shutdown_clients()
    monkeypatch.setattr(bridge,'profile',lambda:'writing')
    for key,value in {'ENABLED':'1','BASE_URL':'http://127.0.0.1:3000','PUBLIC_KEY':'public-test','SECRET_KEY':'secret-test','SERVER_VERSION':'4.59.0'}.items():
        monkeypatch.setenv('EVAL_WRITING_LANGFUSE_'+key,value)
    monkeypatch.setattr(bridge.importlib.metadata,'version',lambda name:'5.0.0')


def test_disabled_and_site_isolation_no_sdk(monkeypatch):
    configure(monkeypatch)
    monkeypatch.setenv('EVAL_WRITING_LANGFUSE_ENABLED','0')
    monkeypatch.setitem(sys.modules,'langfuse',None)
    assert bridge.begin_sample('r','c',0).finish({})['status']=='DISABLED'
    monkeypatch.setenv('EVAL_WRITING_LANGFUSE_ENABLED','1')
    monkeypatch.setattr(bridge,'profile',lambda:'data')
    monkeypatch.delenv('EVAL_DATA_LANGFUSE_ENABLED',raising=False)
    assert bridge.config_status()['status']=='DISABLED'


def test_missing_sdk_and_version_mismatch(monkeypatch):
    configure(monkeypatch)
    monkeypatch.setenv('EVAL_WRITING_LANGFUSE_SERVER_VERSION','4.58.9')
    assert bridge.config_status()['status']=='VERSION_MISMATCH'
    def absent(name):raise bridge.importlib.metadata.PackageNotFoundError(name)
    monkeypatch.setattr(bridge.importlib.metadata,'version',absent)
    assert bridge.config_status()['status']=='SDK_MISSING'


def test_metadata_only_and_export_failure_does_not_mutate_result(monkeypatch):
    configure(monkeypatch);captured=[]
    class Fake:
        def __init__(self,**kwargs):pass
        def start_as_current_observation(self,**kwargs):captured.append(kwargs);return self
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def update(self,**kwargs):captured.append(kwargs)
        def score(self,**kwargs):captured.append(kwargs)
        def flush(self):raise RuntimeError('secret-test body-private')
    monkeypatch.setitem(sys.modules,'langfuse',SimpleNamespace(Langfuse=Fake))
    result={'status':'FAIL','output':{'body':'body-private'},'scores':[{'metric':'private metric','status':'FAIL'}]}
    before=deepcopy(result)
    state=bridge.begin_sample('private-run','private-case',0).finish(result)
    assert result==before and state['status']=='EXPORT_ERROR'
    wire=str(captured)+str(state)
    assert all(s not in wire for s in ('secret-test','body-private','private metric','private-run','private-case'))
    assert 'usage' not in wire


def test_context_exit_once_and_shared_shutdown_at_process_end(monkeypatch):
    configure(monkeypatch);calls=[]
    class Fake:
        def __init__(self,**kwargs):pass
        def start_as_current_observation(self,**kwargs):return self
        def __enter__(self):return self
        def __exit__(self,*args):calls.append('exit')
        def update(self,**kwargs):pass
        def score(self,**kwargs):pass
        def flush(self):calls.append('flush');raise RuntimeError('offline failure')
        def shutdown(self):calls.append('shutdown')
    monkeypatch.setitem(sys.modules,'langfuse',SimpleNamespace(Langfuse=Fake))
    assert bridge.begin_sample('r','c',0).finish({'status':'PASS','scores':[]})['status']=='EXPORT_ERROR'
    assert calls.count('exit')==1
    assert calls.count('shutdown')==0
    assert bridge.begin_sample('r','c2',0).finish({'status':'PASS','scores':[]})['status']=='EXPORT_ERROR'
    assert calls.count('exit')==2 and calls.count('shutdown')==0
    bridge.shutdown_clients()
    assert calls.count('shutdown')==1
