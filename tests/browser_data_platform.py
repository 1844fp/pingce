"""Console -> real finance modules on synthetic read-only data -> evidence and regression."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import uvicorn
from playwright.sync_api import sync_playwright,expect

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def main():
    work=ROOT/'work';work.mkdir(exist_ok=True)
    reports=ROOT/'reports';reports.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='data-browser-',dir=work) as folder:
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        origin=f'http://127.0.0.1:{port}'
        os.environ['EVAL_DB']=str(Path(folder)/'evaluation.db')
        os.environ['EVAL_ARTIFACT_ROOT']=str(Path(folder)/'artifacts')
        os.environ.pop('EVAL_AUTH_CONFIG',None)
        from apps.api import main as api,worker
        stop=threading.Event();worker_errors=[]
        def work():
            try:
                while not stop.is_set():
                    if not worker.work_once():stop.wait(.1)
            except Exception as exc:worker_errors.append(type(exc).__name__)
        server=uvicorn.Server(uvicorn.Config(api.app,host='127.0.0.1',port=port,log_level='error',access_log=False))
        api_thread=threading.Thread(target=server.run,daemon=True);api_thread.start()
        worker_thread=threading.Thread(target=work,daemon=True);worker_thread.start()
        try:
            for _ in range(100):
                try:
                    with urllib.request.urlopen(origin+'/api/v1/health',timeout=.5) as response:
                        if response.status==200:break
                except OSError:time.sleep(.1)
            else:raise RuntimeError('Isolated evaluation API did not start')
            with sync_playwright() as playwright:
                browser=playwright.chromium.launch(channel='msedge',headless=True)
                try:
                    page=browser.new_page(viewport={'width':1440,'height':1050})
                    errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
                    page.goto(origin);page.wait_for_load_state('networkidle')
                    page.get_by_role('button',name='数据中台验收',exact=False).click()
                    page.get_by_role('button',name='准备数据评测',exact=True).click()
                    expect(page.get_by_text('五项合成场景和业务源码依赖已冻结；重复准备会发布新版本。',exact=True)).to_be_visible(timeout=15000)
                    page.get_by_role('button',name='运行财务模块基线',exact=True).click()
                    expect(page.get_by_text('COMPLETED · 通过 5/5 · 失败 0',exact=True)).to_be_visible(timeout=45000)
                    with page.expect_download() as baseline:
                        page.get_by_role('button',name='导出数据证据报告',exact=True).click()
                    baseline.value.save_as(str(reports/'data-platform-baseline.json'))
                    page.get_by_role('button',name='注入口径版本回归',exact=True).click()
                    expect(page.get_by_text('COMPLETED · 通过 0/5 · 失败 5',exact=True)).to_be_visible(timeout=45000)
                    page.get_by_role('button',name='比较选定基线',exact=True).click()
                    expect(page.get_by_text('新增失败 5 · 失败已消除 0',exact=True)).to_be_visible()
                    with page.expect_download() as candidate:
                        page.get_by_role('button',name='导出数据证据报告',exact=True).click()
                    candidate.value.save_as(str(reports/'data-platform-candidate.json'))
                    report=json.loads((reports/'data-platform-candidate.json').read_text(encoding='utf-8'))
                    assert report['run']['summary']['gate']=='FAIL'
                    assert all(row['output']['output']['read_only_query'] for row in report['run']['results'])
                    assert all(row['output']['usage']['modelCalls']==0 for row in report['run']['results'])
                    page.get_by_role('button',name='失败样本转数据回归集',exact=True).click()
                    expect(page.get_by_text('已生成失败回归集：',exact=False)).to_be_visible()
                    audit=page.request.get(origin+'/api/v1/audit').json()
                    assert audit['chain_valid'] and any(event['action']=='report.archived' for event in audit['events'])
                    assert not errors and not worker_errors,(errors,worker_errors)
                    page.screenshot(path=str(reports/'data-platform-console.png'),full_page=True)
                    page.set_viewport_size({'width':390,'height':844})
                    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                    page.screenshot(path=str(reports/'data-platform-mobile.png'),full_page=True)
                    page.set_viewport_size({'width':1440,'height':1050})
                    page.get_by_role('button',name='Agent分工',exact=False).click()
                    expect(page.get_by_role('heading',name='评测 Agent 分工',exact=True)).to_be_visible()
                    roles=page.request.get(origin+'/api/v1/agent-roles').json()
                    assert len(roles['roles'])==8 and all(role['configured'] for role in roles['roles'])
                    assert roles['automatically_running'] is False
                    expect(page.get_by_text('数据服务接入 Agent',exact=True)).to_be_visible()
                    page.screenshot(path=str(reports/'agent-roles.png'),full_page=True)
                    batch=subprocess.run([sys.executable,str(ROOT/'scripts/run_offline.py'),'--suite','data','--url',origin,
                        '--report',str(reports/'data-offline-latest.json')],cwd=ROOT,env={**os.environ,'PYTHONIOENCODING':'utf-8'},capture_output=True,text=True,encoding='utf-8',timeout=60)
                    assert batch.returncode==0,batch.stdout+batch.stderr
                    assert json.loads((reports/'data-offline-latest.json').read_text(encoding='utf-8'))['all_passed']
                    for file,expected in [('data-platform-baseline.json',0),('data-platform-candidate.json',1)]:
                        gate=subprocess.run([sys.executable,str(ROOT/'scripts/check_gate.py'),'--report',str(reports/file)],
                            cwd=ROOT,env={**os.environ,'PYTHONIOENCODING':'utf-8'},capture_output=True,text=True,encoding='utf-8',timeout=15)
                        assert gate.returncode==expected,gate.stdout+gate.stderr
                    print('PASS data platform UI: real modules, five synthetic cases, baseline, version regression, comparison, archive, failure dataset, audit, mobile')
                finally:browser.close()
        finally:
            stop.set();worker_thread.join(timeout=20)
            server.should_exit=True;api_thread.join(timeout=10)
            if worker_thread.is_alive() or api_thread.is_alive():raise RuntimeError('Isolated evaluation service did not stop')


if __name__=='__main__':main()
