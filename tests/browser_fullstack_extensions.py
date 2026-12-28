"""Exercise version pairing, structured human review, compatible comparisons and failure replay."""
import json
from pathlib import Path
import time
from playwright.sync_api import sync_playwright,expect
ROOT=Path(__file__).resolve().parents[1]


def main():
    evidence={}
    with sync_playwright() as playwright:
        browser=playwright.chromium.launch(channel='msedge',headless=True)
        try:
            for site,port in [('writing',8767),('data',8768)]:
                context=browser.new_context(viewport={'width':1440,'height':1100});page=context.new_page()
                origin=f'http://127.0.0.1:{port}';errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
                folder=ROOT/'instances'/site/'reports';folder.mkdir(exist_ok=True)
                page.goto(origin);page.wait_for_load_state('networkidle')
                prepare='准备写作评测' if site=='writing' else '准备数据评测'
                def publish():
                    with page.expect_response(lambda response:response.request.method=='POST' and response.url==origin+'/api/v1/preparations') as posted:
                        page.get_by_role('button',name=prepare,exact=True).click()
                    assert posted.value.status==201
                    identifier=posted.value.json()['id']
                    expect(page.get_by_label('冻结的评测版本组合')).to_have_value(identifier)
                    return identifier
                version=publish();bundle_id=publish()
                assert bundle_id!=version
                suite='modules' if site=='writing' else 'data'
                bundles=page.request.get(origin+'/api/v1/preparations?suite='+suite).json()
                bundle=next(item for item in bundles if item['id']==bundle_id)
                # An unrelated newer resource must not silently replace the selected bundle.
                template='templates/yanxu-writing' if site=='writing' else 'templates/data-platform'
                value=page.request.get(origin+'/api/v1/'+template).json();value['name']='unrelated newer synthetic dataset'
                assert page.request.post(origin+'/api/v1/datasets',data=value).status==201
                def execute(button):
                    with page.expect_response(lambda response:response.request.method=='POST' and response.url==origin+'/api/v1/runs') as posted:
                        page.get_by_role('button',name=button,exact=True).click()
                    assert posted.value.status==201
                    run=posted.value.json();rid=run['id']
                    for _ in range(300):
                        run=page.request.get(origin+'/api/v1/runs/'+rid).json()
                        if run['status'] not in ('QUEUED','RUNNING'):break
                        time.sleep(.1)
                    assert run['status']=='COMPLETED',run
                    return run
                baseline=execute('运行真实模块基线' if site=='writing' else '运行财务模块基线')
                assert baseline['spec']['dataset_id']==bundle['dataset_id']
                assert baseline['spec']['target_id']==bundle['baseline_target_id']
                expect(page.get_by_label('冻结的评测版本组合')).to_have_value(bundle_id)
                if site=='writing':
                    expect(page.get_by_text('待复核 8 · 失败 0',exact=True)).to_be_visible(timeout=10000)
                    cid=baseline['results'][0]['case_id']
                    sample=page.locator('details').filter(has=page.locator('summary span',has_text=cid)).first
                    sample.locator('summary').first.click()
                    sample.get_by_label('复核依据 '+cid,exact=True).fill('合成流程测试，非真实论文作者审签')
                    sample.get_by_label('分维度填写写作质量评分',exact=True).check()
                    for label in ('来源与事实依据','任务完成度','作者要求与修改边界','表达与结构'):
                        sample.get_by_label(cid+' '+label+'分数',exact=True).select_option('3')
                        sample.get_by_label(cid+' '+label+'依据',exact=True).fill('合成字段流转验证，不是内容真实性结论')
                    with page.expect_response(lambda response:response.request.method=='POST' and response.url.endswith('/reviews')) as reviewed:
                        sample.get_by_role('button',name='复核通过',exact=True).click()
                    assert reviewed.value.status==201
                    row=reviewed.value.json()['results'][0]
                    assert len(row['reviews'][-1]['rubric'])==4 and row['original_status']=='NEEDS_REVIEW'
                candidate=execute('注入回归并验证' if site=='writing' else '注入口径版本回归')
                assert candidate['spec']['dataset_id']==baseline['spec']['dataset_id']
                assert candidate['summary']['failed']>0
                expected=candidate['summary']['failed']
                expect(page.get_by_label('比较基线')).to_be_enabled(timeout=10000)
                page.get_by_label('比较基线').select_option(baseline['id'])
                page.get_by_role('button',name='比较选定基线',exact=True).click()
                expect(page.get_by_role('heading',name=f'新增失败 {expected} · 失败已消除 0',exact=True)).to_be_visible()
                replay=execute('用选定基线重跑写作失败样本' if site=='writing' else '用选定基线重跑数据失败样本')
                assert replay['summary']['failed']==0
                assert replay['summary']['total']==expected
                assert replay['summary']['gate']==('NEEDS_REVIEW' if site=='writing' else 'PASS')
                caps=page.request.get(origin+'/api/v1/capabilities').json()
                configured=next(item for item in caps['suites'] if item['suite']==suite)
                assert configured['current_evidence']['run_id']==baseline['id']
                report=page.request.get(origin+'/api/v1/runs/'+replay['id']+'/report').json()
                (folder/'fullstack-replay-report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
                page.screenshot(path=str(folder/'fullstack-completion.png'),full_page=True)
                assert not errors,errors
                evidence[site]={'preparation_id':bundle_id,'baseline':baseline['id'],'candidate':candidate['id'],'replay':replay['id'],
                    'replayed_cases':expected,'replay_gate':replay['summary']['gate'],'structured_rubric_checked':site=='writing','page_errors':errors}
                context.close()
        finally:browser.close()
    (ROOT/'instances/fullstack-extensions-acceptance.json').write_text(json.dumps(evidence,ensure_ascii=False,indent=2),encoding='utf-8')
    print('PASS fullstack: atomic paired versions, unrelated-resource isolation, structured review, compatible comparison, replay, current coverage evidence')


if __name__=='__main__':main()
