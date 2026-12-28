"""Native offline API smoke tests; never a live-service connectivity certificate."""
import importlib.metadata
import json
import os
from pathlib import Path
import socket
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
os.environ.update(DEEPEVAL_TELEMETRY_OPT_OUT='YES',RAGAS_DO_NOT_TRACK='true',LITELLM_LOCAL_MODEL_COST_MAP='True',LANGFUSE_TRACING_ENABLED='false')
def blocked(*a,**k):raise RuntimeError('offline verification forbids network')
socket.socket.connect=blocked
socket.create_connection=blocked

def verify():
    output={'model_calls':0,'live_services_verified':False,'frameworks':{}}
    from integrations.observability.evaluators import evaluate
    for engine,sample in [('deepeval',{'tools_called':['search'],'expected_tools':['search']}),('ragas',{'retrieved_context_ids':['a'],'reference_context_ids':['a']})]:
        result=evaluate(engine,sample)
        output['frameworks'][engine]={**result,'status':'NATIVE_VERIFIED' if result['status']=='MEASURED_NATIVE' else result['status']}
    for package in ('langfuse','litellm'):
        try:
            version=importlib.metadata.version(package)
            if package=='langfuse':
                from langfuse import Langfuse
                client=Langfuse(public_key='pk-lf-offline',secret_key='sk-lf-offline',base_url='http://127.0.0.1:1',tracing_enabled=False)
                with client.start_as_current_observation(as_type='span',name='offline.contract') as span:
                    span.update(metadata={'test_only':True})
                client.shutdown()
            else:
                from litellm import ModelResponse
                from integrations.observability.gateway import normalize_response
                response=ModelResponse(usage={'prompt_tokens':3,'completion_tokens':2,'total_tokens':5})
                assert normalize_response(response.model_dump())['usage']['total_tokens']==5
            output['frameworks'][package]={'status':'NATIVE_VERIFIED','version':version,'scope':'offline API only; tracing disabled/no provider call'}
        except importlib.metadata.PackageNotFoundError:output['frameworks'][package]={'status':'NOT_INSTALLED'}
        except Exception as exc:output['frameworks'][package]={'status':'BLOCKED','error_class':type(exc).__name__}
    return output

if __name__=='__main__':
    result=verify()
    print(json.dumps(result,ensure_ascii=False,indent=2))
