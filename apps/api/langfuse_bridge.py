"""Optional metadata-only OTel SDK export; local evaluation remains authoritative."""
import hashlib
import atexit
import threading
import importlib.metadata
import os
from urllib.parse import urlparse
from apps.api.profiles import profile

_clients={}
_clients_lock=threading.Lock()

def shutdown_clients():
    with _clients_lock:
        clients=list(_clients.values());_clients.clear()
    for client in clients:
        try:client.shutdown()
        except Exception:pass

atexit.register(shutdown_clients)

def _shared_client(site,c):
    from langfuse import Langfuse
    key=(site,c['BASE_URL'],c['PUBLIC_KEY'],c['SECRET_KEY'])
    with _clients_lock:
        if key not in _clients:
            _clients[key]=Langfuse(public_key=c['PUBLIC_KEY'],secret_key=c['SECRET_KEY'],base_url=c['BASE_URL'])
        return _clients[key]


def _configuration():
    site=profile();prefix='EVAL_'+site.upper()+'_LANGFUSE_'
    return site,{k:os.getenv(prefix+k,'') for k in ('ENABLED','BASE_URL','PUBLIC_KEY','SECRET_KEY','SERVER_VERSION')}


def config_status():
    site,c=_configuration()
    state='DISABLED'
    sdk=None
    if site in ('writing','data') and c['ENABLED']=='1':
        state='NOT_CONFIGURED'
        if all(c[k] for k in ('BASE_URL','PUBLIC_KEY','SECRET_KEY','SERVER_VERSION')):
            u=urlparse(c['BASE_URL'])
            if u.scheme not in ('https','http') or not u.hostname or u.username or u.password or u.query or u.fragment:state='INVALID_CONFIG'
            else:
                try:sdk=importlib.metadata.version('langfuse')
                except importlib.metadata.PackageNotFoundError:state='SDK_MISSING'
                else:
                    try:
                        server=tuple(int(n) for n in c['SERVER_VERSION'].split('.'))
                        compatible=(sdk.split('.')[0]=='5' and len(server)==3 and server[0]==4 and server>=(4,59,0)) or (sdk.split('.')[0]=='4' and len(server)==3 and ((server[0]==3 and server>=(3,63,0)) or server[0]==4))
                        state='READY_UNVERIFIED' if compatible else 'VERSION_MISMATCH'
                    except ValueError:state='INVALID_CONFIG'
    return {'status':state,'profile':site,'sdk_version':sdk,'connected':False,'content_export':False,'note':'配置状态不证明远程接收；不导出正文/密钥/异常详情'}


class Sample:
    def __init__(self):
        self.state=config_status();self.client=None;self.context=None;self.span=None

    def finish(self,result):
        if self.span is None:return self.state
        try:
            self.span.update(metadata={'evaluation_status':result.get('status'),'error_type':result.get('error_type')})
            for score in result.get('scores',[]):
                # Status-only categories preserve unknowns without inventing numeric values.
                metric=hashlib.sha256(str(score.get('metric','')).encode()).hexdigest()[:16]
                self.span.score(name='eval-'+metric,value=score.get('status','NEEDS_REVIEW'),data_type='CATEGORICAL')
            context=self.context;self.context=None
            context.__exit__(None,None,None)
            self.client.flush()
            self.state={**self.state,'status':'SUBMITTED_UNCONFIRMED'}
        except Exception as exc:
            self.state={**self.state,'status':'EXPORT_ERROR','error_class':type(exc).__name__}
        finally:
            if self.context is not None:
                context=self.context;self.context=None
                try:context.__exit__(None,None,None)
                except Exception:pass
        return self.state


def begin_sample(run_id,case_id,repetition,context=None):
    session=Sample()
    if session.state['status']!='READY_UNVERIFIED':return session
    try:
        from langfuse import Langfuse
        site,c=_configuration()
        session.client=_shared_client(site,c)
        metadata={'site':site,'run_hash':hashlib.sha256(run_id.encode()).hexdigest(),
                  'case_hash':hashlib.sha256(case_id.encode()).hexdigest(),'repetition':repetition}
        if context:
            metadata.update({key:hashlib.sha256(str(context[key]).encode()).hexdigest() if context.get(key) is not None else None for key in ('trace_id','session_id','agent_name','parent_agent_id')})
        session.context=session.client.start_as_current_observation(as_type='span',name='evaluation.sample',metadata=metadata)
        session.span=session.context.__enter__()
    except Exception as exc:
        session.state={**session.state,'status':'EXPORT_ERROR','error_class':type(exc).__name__}
        if session.context is not None:
            context=session.context;session.context=None
            try:context.__exit__(None,None,None)
            except Exception:pass
    return session
