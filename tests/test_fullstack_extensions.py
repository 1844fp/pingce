import copy
import json
import uuid
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from apps.api import main,worker
from apps.api import preparations
from benchmarks.data_platform.scorer_v2 import evaluate,validate_case


@pytest.fixture
def client(monkeypatch,tmp_path):
    monkeypatch.setenv('EVAL_SERVICE_PROFILE','hub')
    monkeypatch.setattr(main,'DB',str(tmp_path/'extensions.db'));main.init()
    return TestClient(main.app)


def test_atomic_preparation_has_frozen_pair_and_independent_versions(client):
    first=client.post('/api/v1/preparations',json={'suite':'modules'}).json()
    second=client.post('/api/v1/preparations',json={'suite':'modules'}).json()
    assert first['id']!=second['id'] and first['dataset_id']!=second['dataset_id']
    assert first['baseline_target_id']!=second['baseline_target_id']
    assert client.get('/api/v1/preparations?suite=modules').json()[0]['id']==second['id']
    assert client.get('/api/v1/preparations?suite=modules',headers={'X-Project':'other'}).json()==[]


@pytest.mark.parametrize('phase',['preflight','transaction'])
def test_preparation_failure_does_not_leave_partial_resources(client,monkeypatch,phase):
    if phase=='preflight':
        original=main.target_body
        def failing(data):
            if data.mode=='regression':raise HTTPException(503,'synthetic preparation failure')
            return original(data)
        monkeypatch.setattr(main,'target_body',failing)
        assert client.post('/api/v1/preparations',json={'suite':'modules'}).status_code==503
    else:
        monkeypatch.setattr(preparations,'audit_append',lambda *args: (_ for _ in ()).throw(RuntimeError('synthetic transaction failure')))
        with pytest.raises(RuntimeError):client.post('/api/v1/preparations',json={'suite':'modules'})
    with main.connection() as db:
        assert db.execute('SELECT count(*) FROM resources').fetchone()[0]==0
        assert db.execute('SELECT count(*) FROM preparations').fetchone()[0]==0


def test_data_v2_preparation_runs_real_modules(client):
    prep=client.post('/api/v1/preparations',json={'suite':'data'}).json()
    response=client.post('/api/v1/runs',headers={'Idempotency-Key':str(uuid.uuid4())},json={'name':'v2','dataset_id':prep['dataset_id'],'target_id':prep['baseline_target_id'],'timeout_seconds':15})
    assert response.status_code==201,response.text
    worker.work_once();run=client.get('/api/v1/runs/'+response.json()['id']).json()
    assert run['summary']['gate']=='PASS',run
    assert run['spec']['evaluator_version']=='data-platform-v2'
    assert any(s['metric']=='data:unique_key' for s in run['results'][0]['scores'])


@pytest.mark.parametrize(('suite','count'),[('data-http',10),('data-workbench',14),('data-warehouse',2),('data-quality',10),('data-evidence',3),('data-orchestration',5),('data-followup',4),('data-supervision',1)])
def test_native_http_preparation_runs_isolated_datahub(client,monkeypatch,tmp_path,suite,count):
    from apps.api import artifacts
    monkeypatch.setattr(artifacts,'_DEFAULT',artifacts.ArtifactStore(tmp_path/'artifacts'))
    if suite=='data-warehouse':
        import shutil
        from integrations.data_platform.adapter import BUSINESS
        if not shutil.which('initdb') and not (BUSINESS/'work/postgres-runtime/pgsql/bin/initdb.exe').is_file():
            pytest.skip('Local PostgreSQL binaries unavailable')
    if suite=='data-evidence':
        from integrations.data_platform.http_adapter import ANNUAL,MODEL,BUSINESS
        if not all((BUSINESS/path/'manifest.json').is_file() for path in (ANNUAL,MODEL)):
            pytest.skip('Local annual disclosure snapshots or MiniLM weights unavailable')
    response=client.post('/api/v1/preparations',json={'suite':suite})
    assert response.status_code==201,response.text
    preparation=response.json()
    plan={'name':'native HTTP','dataset_id':preparation['dataset_id'],
          'target_id':preparation['baseline_target_id'],'timeout_seconds':55 if suite in ('data-evidence','data-orchestration','data-supervision') else 25}
    response=client.post('/api/v1/runs',headers={'Idempotency-Key':str(uuid.uuid4())},json=plan)
    assert response.status_code==201,response.text
    worker.work_once()
    run=client.get('/api/v1/runs/'+response.json()['id']).json()
    assert run['summary']['gate']=='PASS',[(r['case_id'],r.get('error'),r['output'])
                                           for r in run['results'] if r['status']!='PASS']
    assert run['summary']['passed']==count
    coverage=client.get('/api/v1/capabilities').json()['suites']
    assert next(item for item in coverage if item['suite']==suite)['current_evidence']['run_id']==run['id']
    archive=client.post('/api/v1/runs/'+run['id']+'/archive',json={})
    assert archive.status_code in (200,201),archive.text


def sample(client):
    case=client.get('/api/v1/templates/data-platform?version=v2').json()['cases'][0]
    contract=case['data_contract']
    execution={'output':{**{key:contract[key] for key in ('unit','period','snapshot','metric_version','metric_name','batch_id','permission')},'rows':copy.deepcopy(case['expected']),'sources':['synthetic:ledger']}}
    return case,execution


@pytest.mark.parametrize('change',['source','duplicate','null','period'])
def test_v2_rejects_weak_lineage_and_row_quality(client,change):
    case,execution=sample(client)
    if change=='source':execution['output']['sources']=['unregistered-source']
    elif change=='duplicate':execution['output']['rows']*=2
    elif change=='null':execution['output']['rows'][0]['period']=None
    else:execution['output']['rows'][0]['period']='2027-01'
    assert any(score['status']=='FAIL' for score in evaluate(case,execution))


def test_v2_rejects_inconsistent_reference_at_publish(client):
    dataset=client.get('/api/v1/templates/data-platform?version=v2').json()
    dataset['cases'][0]['expected'][0]['currency']='USD'
    assert client.post('/api/v1/datasets',json=dataset).status_code==422


@pytest.mark.parametrize('period,row',[({'start':'2026-01','end':'2027-12'},'2026-99'),({'start':'2026-02-01','end':'2026-03-10'},'2026-02-31')])
def test_v2_reference_period_must_be_real_calendar_value(client,period,row):
    dataset=client.get('/api/v1/templates/data-platform?version=v2').json()
    dataset['cases'][0]['data_contract']['period']=period
    dataset['cases'][0]['expected'][0]['period']=row
    assert client.post('/api/v1/datasets',json=dataset).status_code==422


def test_structured_writing_review_preserves_original_scores(client):
    prep=client.post('/api/v1/preparations',json={'suite':'modules'}).json()
    run=client.post('/api/v1/runs',headers={'Idempotency-Key':str(uuid.uuid4())},json={'name':'rubric','dataset_id':prep['dataset_id'],'target_id':prep['baseline_target_id']}).json()
    worker.work_once();report=client.get('/api/v1/runs/'+run['id']).json();sample=report['results'][0]
    original=copy.deepcopy(sample['scores'])
    body={'case_id':sample['case_id'],'repetition':0,'decision':'PASS','reason':'合成复核流程测试，不是实际论文审签','rubric':[
        {'dimension':dimension,'score':3,'reason':'合成证据流转验证，不是人工内容判断'} for dimension in ('grounding','completeness','instruction_following','expression')]}
    bad=copy.deepcopy(body);bad['rubric'][0]['score']=2
    assert client.post('/api/v1/runs/'+run['id']+'/reviews',json=bad).status_code==422
    response=client.post('/api/v1/runs/'+run['id']+'/reviews',json=body)
    assert response.status_code==201,response.text
    row=response.json()['results'][0]
    assert row['original_status']=='NEEDS_REVIEW' and row['scores']==original
    assert len(row['reviews'][-1]['rubric'])==4 and row['reviews'][-1]['rubric_version']=='writing-human-rubric-v1'


def test_completed_with_wrong_case_is_incomplete(client):
    dataset=client.post('/api/v1/datasets',json={'name':'coverage','snapshot':'synthetic','cases':[{'id':'one','input':1,'expected':1}]}).json()
    target=client.post('/api/v1/targets',json={'name':'fixture','adapter':'fixture','revision':'1'}).json()
    run=client.post('/api/v1/runs',headers={'Idempotency-Key':str(uuid.uuid4())},json={'name':'coverage','dataset_id':dataset['id'],'target_id':target['id']}).json()
    worker.work_once()
    with main.connection() as db:
        body=json.loads(db.execute('SELECT body FROM results WHERE run_id=?',(run['id'],)).fetchone()[0]);body['case_id']='unknown'
        db.execute('UPDATE results SET body=? WHERE run_id=?',(json.dumps(body),run['id']))
    result=client.get('/api/v1/runs/'+run['id']).json()
    assert result['status']=='COMPLETED' and result['summary']['gate']=='INCOMPLETE'
    assert not result['summary']['coverage_complete']
