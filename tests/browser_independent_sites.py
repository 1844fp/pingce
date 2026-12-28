"""Verify deployed writing/data sites, cross-domain rejection and independent archives."""
import hashlib
import json
from pathlib import Path
from playwright.sync_api import sync_playwright,expect

ROOT=Path(__file__).resolve().parents[1]


def main():
    results={}
    with sync_playwright() as playwright:
        browser=playwright.chromium.launch(channel='msedge',headless=True)
        try:
            for site,port in [('writing',8767),('data',8768)]:
                folder=ROOT/'instances'/site/'reports';folder.mkdir(parents=True,exist_ok=True)
                context=browser.new_context(viewport={'width':1440,'height':1050})
                page=context.new_page();errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
                origin=f'http://127.0.0.1:{port}'
                page.goto(origin);page.wait_for_load_state('networkidle')
                assert page.request.get(origin+'/api/v1/health').json()['service_profile']==site
                if site=='writing':
                    expect(page).to_have_title('衡尺 · 写作评测站')
                    assert page.get_by_role('button',name='数据中台验收',exact=False).count()==0
                    page.get_by_role('button',name='准备写作评测',exact=True).click()
                    expect(page.get_by_text('用例已发布，目标源码哈希已冻结。重复准备会创建独立新版本。')).to_be_visible(timeout=15000)
                    page.get_by_role('button',name='运行真实模块基线',exact=True).click()
                    expect(page.get_by_text('待复核 8 · 失败 0',exact=True)).to_be_visible(timeout=45000)
                    button='导出证据报告';other='data-platform'
                else:
                    expect(page).to_have_title('衡尺 · 数据评测站')
                    assert page.get_by_role('button',name='写作验收',exact=False).count()==0
                    page.get_by_role('button',name='准备数据评测',exact=True).click()
                    expect(page.get_by_text('五项合成场景和业务源码依赖已冻结；重复准备会发布新版本。',exact=True)).to_be_visible(timeout=15000)
                    page.get_by_role('button',name='运行财务模块基线',exact=True).click()
                    expect(page.get_by_text('COMPLETED · 通过 5/5 · 失败 0',exact=True)).to_be_visible(timeout=45000)
                    button='导出数据证据报告';other='yanxu-writing'
                with page.expect_download() as download:page.get_by_role('button',name=button,exact=True).click()
                destination=folder/'independent-site-report.json';download.value.save_as(str(destination))
                report=json.loads(destination.read_text(encoding='utf-8'))
                assert report['run']['spec']['evaluator_version']==('yanxu-writing-v1' if site=='writing' else 'data-platform-v2')
                assert page.request.get(origin+'/api/v1/templates/'+other).status==404
                wrong={'name':'other','snapshot':'s','cases':[{'id':'one','input':1,'expected':1}]}
                assert page.request.post(origin+'/api/v1/datasets',data=wrong).status==422
                if results:
                    assert page.request.get(origin+'/api/v1/runs/'+results['writing']['run_id']).status==404
                roles=page.request.get(origin+'/api/v1/agent-roles').json()['roles']
                assert len(roles)==5 and all(role['configured'] for role in roles)
                assert not errors,errors
                page.screenshot(path=str(folder/'independent-site.png'),full_page=True)
                page.set_viewport_size({'width':390,'height':844})
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                page.screenshot(path=str(folder/'independent-site-mobile.png'),full_page=True)
                key=ROOT/'instances'/site/'data/artifacts/.integrity-key'
                results[site]={'run_id':report['run']['id'],'gate':report['run']['summary']['gate'],'roles':len(roles),
                    'artifact_key_sha256':hashlib.sha256(key.read_bytes()).hexdigest(),'page_errors':errors}
                context.close()
            assert results['writing']['artifact_key_sha256']!=results['data']['artifact_key_sha256']
        finally:browser.close()
    (ROOT/'instances/independent-sites-acceptance.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
    print('PASS independent sites: separate UI, API profile, history, worker execution, roles, keys, archives, mobile, cross-domain rejection')


if __name__=='__main__':main()
