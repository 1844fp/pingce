from uuid import uuid4
from fastapi.testclient import TestClient
from apps.api import main,worker
from scripts.export_writing_decision_html import render_report


def test_export_uses_api_history_and_suppresses_content(tmp_path,monkeypatch):
    monkeypatch.setattr(main,'DB',str(tmp_path/'report-demo.db'))
    main.init()
    client=TestClient(main.app)
    def post(path, body):
        r=client.post('/api/v1'+path,json=body,headers={'Idempotency-Key':str(uuid4())})
        assert r.is_success, r.text
        return r.json()
    def get(path):
        r=client.get(path)
        assert r.is_success, r.text
        return r.json()
    def run(dataset, mode, version):
        target=post('/targets',dict(name='合成测试',adapter='fixture',mode=mode,revision=version))
        item=post('/runs',dict(name='报告演示',dataset_id=dataset,target_id=target['id']))
        assert worker.work_once()
        return item['id']
    ds=post('/datasets',dict(name='写作输出契约',snapshot='合成快照',cases=[dict(
        id='引文核查 <示例>',input={'prompt':'PRIVATE_INPUT_MUST_NOT_EXPORT'},expected='PRIVATE_OUTPUT_MUST_NOT_EXPORT',
        tags=['edge'])]))
    source=run(ds['id'],'regression','演示初版')
    regression=post(f'/runs/{source}/regression-dataset',{})
    fixed=run(regression['id'],'correct','演示修订版')
    issue=regression['issue_ids'][0]
    post(f'/badcases/{issue}/verify',dict(run_id=fixed,owner='演示'))
    html=render_report(get,source,synthetic=True)
    assert '<示例>' not in html and '&lt;示例&gt;' in html
    assert 'REGRESSION_PASSED' in html and issue in html
    assert 'PRIVATE_' not in html and '合成用例演示' in html
    (tmp_path/'双层报告.html').write_text(html,encoding='utf-8')
