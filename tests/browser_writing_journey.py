"""Original writing UI/API, synthetic user material, isolated local storage, no model.

Run explicitly; not collected by pytest. All evidence stays inside this project.
"""
import hashlib
import json
import os
import re
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

from playwright.sync_api import sync_playwright,expect

ROOT=Path(__file__).resolve().parents[1]
BUSINESS=Path('E:/AI/codex/writing-site')


def source_manifest():
    paths=[BUSINESS/'server.mjs',BUSINESS/'package.json',BUSINESS/'package-lock.json']
    paths+=list((BUSINESS/'src').rglob('*.mjs'))+list((BUSINESS/'web').glob('*'))
    return {str(p.relative_to(BUSINESS)).replace('\\','/'):hashlib.sha256(p.read_bytes()).hexdigest() for p in paths if p.is_file()}


def main(report_directory=None,work_directory=None):
    reports=Path(report_directory) if report_directory else ROOT/'reports'
    if not reports.resolve().is_relative_to(ROOT):raise ValueError('Reports must stay inside evaluation project')
    reports.mkdir(parents=True,exist_ok=True)
    work=Path(work_directory) if work_directory else ROOT/'work'
    if not work.resolve().is_relative_to(ROOT):raise ValueError('Work must stay inside evaluation project')
    work.mkdir(parents=True,exist_ok=True)
    before=source_manifest()
    with tempfile.TemporaryDirectory(prefix='writing-journey-',dir=work) as folder:
        storage=Path(folder)
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        origin=f'http://127.0.0.1:{port}'
        env={k:v for k,v in os.environ.items() if k.upper() in ('PATH','SYSTEMROOT','WINDIR','TEMP','TMP','COMSPEC','PATHEXT','USERPROFILE','LOCALAPPDATA')}
        with (storage/'server.log').open('w',encoding='utf-8') as log:
            server=subprocess.Popen(['node',str(ROOT/'scripts/serve_writing_journey.mjs'),str(storage),str(port)],
                cwd=ROOT,env=env,stdout=log,stderr=log,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
            try:
                for _ in range(100):
                    if server.poll() is not None:raise RuntimeError('Writing service exited: '+(storage/'server.log').read_text(encoding='utf-8'))
                    try:
                        with urllib.request.urlopen(origin+'/api/v2/health',timeout=.5) as response:
                            if response.status==200:break
                    except OSError:time.sleep(.1)
                else:raise RuntimeError('Writing service did not become ready')
                return run_browser(origin,storage,reports,before)
            finally:
                if server.poll() is None:server.terminate()
                server.wait(timeout=10)


def run_browser(origin,storage,reports,before):
    errors=[];external=[];requests=[];checks=[]
    with sync_playwright() as playwright:
        browser=playwright.chromium.launch(channel='msedge',headless=True)
        context=browser.new_context(viewport={'width':1440,'height':1050},service_workers='block')
        def route(request):
            if request.request.url.startswith(origin+'/'):request.continue_()
            else:external.append(request.request.url);request.abort()
        context.route('**/*',route)
        page=context.new_page();page.on('pageerror',lambda error:errors.append(str(error)))
        page.on('response',lambda response: requests.append({'method':response.request.method,'path':response.url.removeprefix(origin),'status':response.status}) if response.url.startswith(origin+'/api/') else None)
        try:
            page.goto(origin);page.wait_for_load_state('networkidle')
            expect(page.locator('#saveState')).to_have_text('已保存到项目存储')
            page.locator('[data-enter="current"]').first.click()
            page.locator('#profileBtn').click()
            form=page.locator('#profileForm')
            form.locator('[name="name"]').fill('评测中台合成网页验收')
            form.locator('[name="title"]').fill('合成材料的来源核对研究')
            form.locator('[name="discipline"]').fill('教育学')
            form.locator('[name="direction"]').fill('离线浏览器验收，不代表真实研究')
            form.locator('button[type="submit"]').click()
            expect(page.locator('#modal')).not_to_be_visible()
            expect(page.locator('#researchTitle')).to_have_text('合成材料的来源核对研究')
            checks.append('project_profile_saved')
            page.locator('[data-stage="references"]').click()
            page.locator('#addEvidence').click()
            evidence=page.locator('#evidenceForm')
            evidence.locator('[name="title"]').fill('SYNTHETIC 来源片段')
            evidence.locator('[name="locator"]').fill('合成第7页')
            evidence.locator('[name="text"]').fill('合成材料：样本量为30，观察期为2025年。仅用于页面验收。')
            evidence.locator('button[type="submit"]').click()
            expect(page.locator('#evidenceCount')).to_contain_text('1')
            checks.append('evidence_saved')
            page.locator('[data-stage="draft"]').click()
            page.locator('#importDraft').click()
            draft='## 方法\n合成研究使用访谈方法，样本量为30，观察期为2025年。[1]\n\n## 结果\n此处仅展示合成文本，不能据此作出真实研究结论。'
            page.locator('#draftForm [name="text"]').fill(draft)
            page.locator('#draftForm button[type="submit"]').click()
            expect(page.locator('#modal')).to_contain_text('共 2 节')
            expect(page.locator('#modal ins')).to_contain_text(['样本量为30','仅展示合成文本'])
            page.locator('#acceptManuscript').click()
            expect(page.locator('#modal')).not_to_be_visible()
            expect(page.locator('#sectionCount')).to_contain_text('2')
            checks.append('draft_import_saved')
            page.locator('[data-stage="revise"]').click()
            page.locator('[data-run="rules"]').click()
            expect(page.locator('[data-tab="result"]')).to_have_class(re.compile('active'),timeout=20000)
            expect(page.locator('#taskBar')).not_to_be_visible()
            project_id=page.evaluate("localStorage.getItem('yx-current')")
            def project():
                response=page.request.get(origin+'/api/v2/projects/'+project_id)
                assert response.ok,response.status
                return response.json()['project']
            audited=project()
            assert audited['outputs'].get('revise'),audited['outputs'].keys()
            assert audited['job']['status']!='running'
            checks.append('rules_completed_and_saved')
            page.locator('[data-stage="draft"]').click()
            page.locator('[data-tab="result"]').click()
            with page.expect_download() as exported:
                page.locator('#exportStage').click()
            manuscript=reports/'writing-journey-draft.md'
            exported.value.save_as(str(manuscript))
            text=manuscript.read_text(encoding='utf-8')
            assert '样本量为30' in text and '[1]' in text and '2025年' in text
            checks.append('markdown_export_preserves_source_tokens')
            with page.expect_download() as backup:
                page.locator('#backupBtn').click()
            backup_file=reports/'writing-journey-backup.json'
            backup.value.save_as(str(backup_file))
            saved=json.loads(backup_file.read_text(encoding='utf-8'))
            assert saved['backupSchema']=='yanxu-project-backup/1' and 'id' not in saved
            assert saved['profile']['title']==audited['profile']['title']
            assert saved['outputs']['draft']['sections']==audited['outputs']['draft']['sections']
            assert len(saved['outputs']['draft']['sections'])==2
            checks.append('project_backup_downloaded')
            page.locator('#importDraft').click()
            page.locator('#draftForm [name="text"]').fill(draft.replace('样本量为30','样本量为31'))
            page.locator('#draftForm button[type="submit"]').click()
            expect(page.locator('#modal')).to_contain_text('核对修改后保存')
            expect(page.locator('#modal ins')).to_contain_text(['1'])
            expect(page.locator('#modal del')).to_contain_text(['0'])
            page.locator('#acceptManuscript').click()
            expect(page.locator('#modal')).not_to_be_visible()
            edited=project()
            assert '样本量为31' in edited['outputs']['draft']['sections'][0]['body']
            original=next(v for v in edited['manuscriptVersions'] if v['stage']=='draft' and any('样本量为30' in s['body'] for s in v['output']['sections']))
            page.locator('[data-tab="history"]').click()
            with page.expect_response(lambda r:r.url.endswith('/restore') and r.request.method=='POST') as restore:
                page.locator('[data-manuscript-version="'+original['id']+'"]').click()
            assert restore.value.ok
            restored=project()
            assert '样本量为30' in restored['outputs']['draft']['sections'][0]['body']
            assert any('样本量为31' in s['body'] for v in restored['manuscriptVersions'] if v['stage']=='draft' for s in v['output']['sections'])
            checks.append('version_diff_restore_preserves_changed_checkpoint')
            page.reload();page.wait_for_load_state('networkidle')
            expect(page.locator('#saveState')).to_have_text('已保存到项目存储')
            assert project()['outputs']['draft']['sections']==restored['outputs']['draft']['sections']
            checks.append('reload_preserves_project')
            page.locator('#backupFile').set_input_files(str(backup_file))
            expect(page.locator('#toast')).to_contain_text('已恢复为新项目')
            imported_id=page.evaluate("localStorage.getItem('yx-current')")
            assert imported_id!=project_id
            response=page.request.get(origin+'/api/v2/projects/'+imported_id)
            assert response.ok
            imported=response.json()['project']
            assert imported['outputs']['draft']['sections']==saved['outputs']['draft']['sections']
            assert project()['outputs']['draft']['sections']==restored['outputs']['draft']['sections']
            checks.append('backup_import_creates_new_project_preserves_original')
            page.screenshot(path=str(reports/'writing-journey.png'),full_page=True)
            page.set_viewport_size({'width':390,'height':844})
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            page.screenshot(path=str(reports/'writing-journey-mobile.png'),full_page=True)
            checks.append('mobile_layout_no_horizontal_overflow')
            if errors:raise AssertionError(errors)
            if external:raise AssertionError('Unexpected browser outbound requests')
            network=json.loads((storage/'network-attempts.json').read_text())
            if network['attempts']:raise AssertionError('Unexpected server outbound fetch')
            if source_manifest()!=before:raise AssertionError('Business source changed during journey')
            report={'schema_version':'writing-browser-journey-v1','status':'PASS','created_at':time.time(),'synthetic':True,'model_calls':0,
                'server_outbound_attempts':network['attempts'],'browser_outbound_attempts':len(external),
                'checks':checks,'api_requests':requests,'source_manifest':before,'page_errors':errors,
                'limits':['Original application with synthetic user input and outbound fetch disabled; not real-model generation quality or complete business coverage.',
                          'Browser requests are restricted by Playwright routing; server attempts count global fetch calls, not operating-system-wide network events.']}
            (reports/'writing-browser-journey.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
            print('PASS writing browser journey: '+', '.join(checks))
            return report
        except Exception as exc:
            failure={'schema_version':'writing-browser-journey-v1','status':'FAIL' if isinstance(exc,AssertionError) else 'ERROR',
                     'created_at':time.time(),'synthetic':True,'completed_checks':checks,'error_type':type(exc).__name__,
                     'source_manifest':before,'page_errors':errors}
            (reports/'writing-browser-journey.json').write_text(json.dumps(failure,ensure_ascii=False,indent=2),encoding='utf-8')
            page.screenshot(path=str(reports/'writing-journey-failure.png'),full_page=True)
            raise
        finally:context.close();browser.close()


if __name__=='__main__':main()
