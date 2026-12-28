"""Isolated console -> API -> worker -> original writing website -> archive smoke test."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from playwright.sync_api import sync_playwright,expect

ROOT=Path(__file__).resolve().parents[1]


def main():
    work=ROOT/'work';work.mkdir(exist_ok=True)
    reports=ROOT/'reports';reports.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='console-browser-',dir=work) as folder:
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        origin=f'http://127.0.0.1:{port}'
        env={**os.environ,'EVAL_DB':str(Path(folder)/'console.db'),'EVAL_ARTIFACT_ROOT':str(Path(folder)/'artifacts')}
        env.pop('EVAL_AUTH_CONFIG',None)
        processes=[]
        with (Path(folder)/'services.log').open('w',encoding='utf-8') as log:
            try:
                for args in (['-m','uvicorn','apps.api.main:app','--host','127.0.0.1','--port',str(port)],['-m','apps.api.worker']):
                    processes.append(subprocess.Popen([sys.executable,*args],cwd=ROOT,env=env,stdout=log,stderr=log,
                        creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0))
                for _ in range(100):
                    if any(p.poll() is not None for p in processes):raise RuntimeError('Isolated service exited')
                    try:
                        with urllib.request.urlopen(origin+'/api/v1/health',timeout=.5) as response:
                            if response.status==200:break
                    except OSError:time.sleep(.1)
                else:raise RuntimeError('Isolated console did not start')
                with sync_playwright() as playwright:
                    browser=playwright.chromium.launch(channel='msedge',headless=True)
                    try:
                        page=browser.new_page(viewport={'width':1440,'height':1050})
                        errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
                        page.goto(origin);page.wait_for_load_state('networkidle')
                        page.get_by_label('评测范围',exact=True).select_option('browser')
                        page.get_by_role('button',name='准备写作评测',exact=True).click()
                        expect(page.get_by_text('用例已发布，目标源码哈希已冻结。重复准备会创建独立新版本。')).to_be_visible(timeout=15000)
                        page.get_by_role('button',name='运行真实模块基线',exact=True).click()
                        expect(page.get_by_text('待复核 1 · 失败 0',exact=True)).to_be_visible(timeout=60000)
                        with page.expect_download() as download:
                            page.get_by_role('button',name='导出证据报告',exact=True).click()
                        destination=reports/'console-browser-journey-report.json'
                        download.value.save_as(str(destination))
                        report=json.loads(destination.read_text(encoding='utf-8'))
                        assert report['run']['spec']['target']['adapter']=='yanxu-browser'
                        assert report['run']['summary']['gate']=='NEEDS_REVIEW'
                        assert report['run']['results'][0]['output']['output']['checks_completed']==10
                        audit=page.request.get(origin+'/api/v1/audit').json()
                        assert audit['chain_valid'] and any(e['action']=='report.archived' for e in audit['events'])
                        assert not errors,errors
                        page.screenshot(path=str(reports/'console-browser-journey.png'),full_page=True)
                        print('PASS console browser journey: prepare, queue, real website, review gate, archive, audit')
                    finally:browser.close()
            finally:
                for process in processes:
                    if process.poll() is None:process.terminate()
                for process in processes:process.wait(timeout=10)


if __name__=='__main__':main()
