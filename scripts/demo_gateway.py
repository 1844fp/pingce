"""Real loopback HTTP target -> local tool gateway -> worker scoring, with synthetic text."""
import json
import argparse
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import httpx
import uvicorn

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def main(browser_check=False):
    work=ROOT/'work';work.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='gateway-demo-',dir=work) as folder:
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        origin=f'http://127.0.0.1:{port}'
        os.environ['EVAL_DB']=str(Path(folder)/'demo.db')
        os.environ['EVAL_GATEWAY_BASE_URL']=origin
        os.environ['EVAL_ALLOWED_HOSTS']='127.0.0.1'
        os.environ.pop('EVAL_AUTH_CONFIG',None)
        reports=[]
        class Target(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                mode=self.path.lstrip('/')
                if mode not in ('normal','missing','duplicate'):
                    self.send_error(404);return
                request=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                gateway=request['context']['tool_gateway']
                with httpx.Client(trust_env=False,follow_redirects=False,timeout=5) as client:
                    def invoke(name):
                        response=client.post(gateway['calls_url'],headers={'Authorization':gateway['authorization']},
                            json={'tool':name,'text':'SYNTHETIC local tool evidence'})
                        response.raise_for_status()
                    if mode!='missing':invoke('text.sha256')
                    invoke('text.length')
                    if mode=='duplicate':invoke('text.length')
                # Self-claimed success is identical in all variants and cannot override server records.
                body=json.dumps({'output':42,'actions':[],'process_trace_complete':True,
                    'process_events':[{'kind':'tool','name':'text.sha256','status':'OK'}]}).encode()
                self.send_response(200);self.send_header('Content-Type','application/json')
                self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
        target=ThreadingHTTPServer(('127.0.0.1',0),Target)
        thread=threading.Thread(target=target.serve_forever,daemon=True);thread.start()
        with (Path(folder)/'api.log').open('w',encoding='utf-8') as log:
            api_server=uvicorn.Server(uvicorn.Config('apps.api.main:app',host='127.0.0.1',port=port,log_level='error',access_log=False))
            api_thread=threading.Thread(target=api_server.run,daemon=True);api_thread.start()
            try:
                with httpx.Client(base_url=origin,trust_env=False,follow_redirects=False,timeout=15) as api:
                    for _ in range(100):
                        if not api_thread.is_alive():raise RuntimeError('Demo API exited')
                        try:
                            if api.get('/api/v1/health').status_code==200:break
                        except httpx.TransportError:time.sleep(.1)
                    else:raise RuntimeError('Demo API not ready')
                    from apps.api.worker import work_once
                    def post(path,body,headers=None):
                        response=api.post('/api/v1/'+path,json=body,headers=headers);response.raise_for_status();return response.json()
                    dataset=post('datasets',{'name':'网关证据合成演练','snapshot':'synthetic-gateway-v1','cases':[{
                        'id':'one','input':'synthetic','expected':42,'process_contract':{
                            'required_actions':['text.sha256'],'max_calls':{'text.length':1}}}]})
                    for mode in ('normal','missing','duplicate'):
                        tg=post('targets',{'name':mode,'adapter':'http','revision':'synthetic-gateway-v1','tool_gateway':True,
                            'url':f'http://127.0.0.1:{target.server_port}/{mode}'})
                        run=post('runs',{'name':mode,'dataset_id':dataset['id'],'target_id':tg['id'],'timeout_seconds':10},
                            {'Idempotency-Key':str(uuid.uuid4())})
                        if not work_once():raise RuntimeError('Worker did not claim task')
                        response=api.get('/api/v1/runs/'+run['id']+'/report');response.raise_for_status()
                        report=response.json();reports.append(report)
                        expected='NEEDS_REVIEW' if mode=='normal' else 'FAIL'
                        if report['run']['summary']['gate']!=expected:raise AssertionError(report)
                        print(mode+': '+expected)
                    audit=api.get('/api/v1/audit').json()
                    assert audit['chain_valid'] and any(e['action']=='gateway.closed' for e in audit['events'])
                    if browser_check:
                        from playwright.sync_api import sync_playwright,expect
                        with sync_playwright() as playwright:
                            browser=playwright.chromium.launch(channel='msedge',headless=True)
                            try:
                                page=browser.new_page(viewport={'width':1440,'height':1050})
                                errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
                                page.goto(origin);page.wait_for_load_state('networkidle')
                                page.get_by_role('button',name='被测服务',exact=False).click()
                                page.get_by_label('名称',exact=True).fill('浏览器注册网关目标')
                                page.get_by_label('适配器',exact=True).select_option('http')
                                page.get_by_label('服务 URL',exact=True).fill(f'http://127.0.0.1:{target.server_port}/normal')
                                page.get_by_label('启用本机工具网关记录',exact=True).check()
                                page.get_by_role('button',name='注册版本',exact=True).click()
                                expect(page.get_by_text('浏览器注册网关目标',exact=True)).to_be_visible()
                                stored=api.get('/api/v1/resources/target').json()
                                assert next(t for t in stored if t['name']=='浏览器注册网关目标')['body']['tool_gateway']
                                page.get_by_role('button',name='实验工作台',exact=False).click()
                                expect(page.get_by_role('heading',name='网关工具记录',exact=True)).to_be_visible()
                                page.get_by_text('one · 第 1 次 · 3 次调用',exact=True).click()
                                expect(page.get_by_text('目标已返回，记录已封存',exact=True)).to_be_visible()
                                assert not errors,errors
                                destination=ROOT/'reports/gateway-console.png';destination.parent.mkdir(exist_ok=True)
                                page.screenshot(path=str(destination),full_page=True)
                                print('PASS gateway UI: opt-in registration and server receipt display')
                            finally:browser.close()
            finally:
                target.shutdown();target.server_close();thread.join(timeout=5)
                api_server.should_exit=True;api_thread.join(timeout=10)
                if api_thread.is_alive():raise RuntimeError('Demo API did not stop')
        destination=ROOT/'reports/gateway-demo.json';destination.parent.mkdir(exist_ok=True)
        destination.write_text(json.dumps({'synthetic':True,'model_calls':0,'browser_checked':browser_check,'scope':'Two pure local tools observed by gateway; outside-gateway behavior not covered.',
            'reports':reports},ensure_ascii=False,indent=2),encoding='utf-8')
        print(destination)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--browser',action='store_true',help='Also verify console registration and receipt display with Edge/Playwright')
    main(parser.parse_args().browser)
