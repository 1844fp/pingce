"""Run ID-only native checks without permitting network connections."""
import json
import socket
import sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from integrations.observability.evaluators import evaluate,status


def verify():
    original=socket.socket.connect
    def deny(sock,address,*args,**kwargs):
        # Windows asyncio creates its internal wake-up socket pair on loopback.
        if isinstance(address,tuple) and address[0] in ('127.0.0.1','::1'):
            return original(sock,address,*args,**kwargs)
        raise RuntimeError('external network disabled for native verification')
    socket.socket.connect=deny
    try:
        cases=[]
        for name,sample,expected in [
            ('complete',{'retrieved_context_ids':['a','b'],'reference_context_ids':['a','b']},1.0),
            ('partial',{'retrieved_context_ids':['a'],'reference_context_ids':['a','b']},0.5),
            ('missing',{'retrieved_context_ids':['x'],'reference_context_ids':['a','b']},0.0),
            ('empty_reference',{'retrieved_context_ids':['a'],'reference_context_ids':[]},None)]:
            result=evaluate('ragas',sample)
            passed=result['score']==expected and result['status']==('NOT_APPLICABLE' if expected is None else 'MEASURED_NATIVE')
            cases.append({'name':name,'expected':expected,'result':result,'passed':passed})
        return {'schema_version':'ragas-native-v1','python':sys.executable,'dependency':status()['ragas'],
                'cases':cases,'passed':all(c['passed'] for c in cases),'external_network_connections_allowed':False,
                'loopback_allowed_for_asyncio':True,
                'model_calls':0,'material':'synthetic context IDs only','real_quality_validated':False}
    finally:socket.socket.connect=original


if __name__=='__main__':
    report=verify()
    target=ROOT/'reports/ragas-native-20261122.json'
    target.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'passed':report['passed'],'report':str(target),'dependency':report['dependency']}))
    raise SystemExit(0 if report['passed'] else 1)
