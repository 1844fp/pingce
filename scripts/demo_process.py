"""Run the process contract through API, worker and loopback synthetic HTTP targets.

No real model, business project or active evaluation database is used.
"""
import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def main():
    work=ROOT/'work';work.mkdir(exist_ok=True)
    contract={'required_actions':['search'],'max_calls':{'save':1},'handoffs':[
        {'from_agent':'research','to_agent':'writer','required_fields':['sources','snapshot']}]}
    baseline={'output':'synthetic draft','actions':[],'process_trace_complete':True,'process_events':[
        {'kind':'tool','name':'search','status':'OK'},
        {'kind':'tool','name':'save','status':'OK'},
        {'kind':'handoff','from_agent':'research','to_agent':'writer','status':'OK','payload':{'sources':['synthetic'],'snapshot':'fixed'}}]}
    responses={'baseline':baseline}
    for mode in ('missing-action','duplicate-call','handoff-gap'):
        response=copy.deepcopy(baseline)
        if mode=='missing-action':response['process_events'].pop(0)
        elif mode=='duplicate-call':response['process_events'].append({'kind':'tool','name':'save','status':'ERROR'})
        else:response['process_events'][-1]['payload'].pop('snapshot')
        responses[mode]=response

    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_POST(self):
            mode=self.path.lstrip('/')
            if mode not in responses:
                self.send_error(404);return
            length=int(self.headers.get('Content-Length','0'))
            if not 0<=length<=2_000_000:
                self.send_error(413);return
            self.rfile.read(length)
            body=json.dumps(responses[mode]).encode()
            self.send_response(200)
            self.send_header('Content-Type','application/json')
            self.send_header('Content-Length',str(len(body)))
            self.end_headers();self.wfile.write(body)

    with tempfile.TemporaryDirectory(prefix='process-demo-',dir=work) as folder:
        os.environ['EVAL_DB']=str(Path(folder)/'demo.db')
        os.environ['EVAL_ALLOWED_HOSTS']='127.0.0.1'
        os.environ.pop('EVAL_AUTH_CONFIG',None)
        from fastapi.testclient import TestClient
        from apps.api.main import app
        from apps.api.worker import work_once
        client=TestClient(app)
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        reports=[]
        try:
            response=client.post('/api/v1/datasets',json={'name':'合成过程契约演练','snapshot':'synthetic-process-v1','cases':[
                {'id':'process-one','input':{'synthetic':True},'expected':'synthetic draft','process_contract':contract}]})
            response.raise_for_status();ds=response.json()
            for mode in responses:
                response=client.post('/api/v1/targets',json={'name':mode,'adapter':'http','revision':'synthetic-process-v1',
                    'url':f'http://127.0.0.1:{server.server_port}/{mode}'})
                response.raise_for_status();target=response.json()
                response=client.post('/api/v1/runs',headers={'Idempotency-Key':str(uuid.uuid4())},json={
                    'name':mode,'dataset_id':ds['id'],'target_id':target['id']})
                response.raise_for_status();rid=response.json()['id']
                if not work_once():raise RuntimeError('worker did not claim run')
                response=client.get('/api/v1/runs/'+rid+'/report');response.raise_for_status()
                report=response.json();reports.append(report)
                expected='NEEDS_REVIEW' if mode=='baseline' else 'FAIL'
                if report['run']['summary']['gate']!=expected:raise RuntimeError(f'{mode}: unexpected gate')
                print(mode+': '+expected)
        finally:
            server.shutdown();thread.join(timeout=5);server.server_close();client.close()
        destination=ROOT/'reports'/'process-demo.json';destination.parent.mkdir(exist_ok=True)
        destination.write_text(json.dumps({'synthetic':True,'model_calls':0,'limits':'Fixed synthetic responses test platform checks, not real agent capability or independent tool audit.','reports':reports},ensure_ascii=False,indent=2),encoding='utf-8')
        print(destination)


if __name__=='__main__':main()
