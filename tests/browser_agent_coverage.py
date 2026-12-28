"""Explicit browser acceptance against the local writing API, without mocks."""
import json
from pathlib import Path
from playwright.sync_api import sync_playwright, expect

ROOT=Path(__file__).resolve().parents[1]
DESTINATION=ROOT/'instances/writing/reports/agent-coverage/browser'


def main():
    DESTINATION.mkdir(parents=True,exist_ok=True)
    with sync_playwright() as playwright:
        browser=playwright.chromium.launch(channel='msedge',headless=True)
        try:
            page=browser.new_page(viewport={'width':1440,'height':1000})
            errors=[]
            page.on('pageerror',lambda error:errors.append(str(error)))
            page.goto('http://127.0.0.1:8767',wait_until='networkidle')
            expect(page.get_by_role('heading',name='写作验收',exact=True)).to_be_visible()
            page.get_by_label('评测范围',exact=True).select_option('agents')
            expect(page.get_by_role('heading',name='逐 Agent 任务覆盖')).to_be_visible()
            expect(page.get_by_text('诊断验证 187/187',exact=False)).to_be_visible(timeout=15000)
            expect(page.get_by_role('heading',name='逐 Agent 质量与行为反馈')).to_be_visible()
            expect(page.get_by_text('配置覆盖不代表真实模型能力通过。',exact=False)).to_be_visible()
            page.get_by_role('button',name='显示更多样本',exact=True).click()
            page.get_by_role('button',name='收起样本',exact=True).click()
            page.evaluate('window.scrollTo(0,0)')
            page.screenshot(path=str(DESTINATION/'desktop.png'),full_page=False)
            page.set_viewport_size({'width':390,'height':844})
            assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth'), 'Mobile horizontal overflow'
            page.screenshot(path=str(DESTINATION/'mobile.png'),full_page=False)
            assert not errors,errors
            (DESTINATION/'acceptance.json').write_text(json.dumps({'passed':True,'page_errors':errors,
                'checks':['real_api_coverage','187_diagnostics_verified','agent_feedback','synthetic_limit_visible'],
                'model_calls':0},ensure_ascii=False,indent=2),encoding='utf-8')
            print('Browser agent coverage acceptance passed')
        finally:
            browser.close()


if __name__=='__main__':main()
