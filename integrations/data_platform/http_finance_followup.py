"""Budget and backtest scenarios with fixed synthetic references."""
import hashlib
import json

from http_workbench import checked

REGISTER = '/api/v1/finance/registers'
BACKTEST = '/api/v1/cfo/backtests'
INPUT = '/api/v1/cfo/inputs'


def budget(client, login, batch):
    form = {'external_id':'budget-d02', 'kind':'budget','period':'2026-03',
            'department':'D02','currency':'CNY','amount':'40.00','data_kind':'simulated'}
    submitted = checked(client.post(REGISTER,json=form))
    zero = checked(client.post(REGISTER,json={**form,'external_id':'budget-d01','department':'D01','amount':'0.00'}))
    usd = checked(client.post(REGISTER,json={**form,'external_id':'budget-usd','currency':'USD','amount':'100.00'}))
    if any(response.status_code!=201 for response in (submitted,zero,usd)):
        return {'registration':[submitted.status_code,zero.status_code,usd.status_code]}
    ids = {'D01':[zero.json()['id']],'D02':[submitted.json()['id']],'D03':[]}
    replay = checked(client.post(REGISTER,json=form))
    conflict = checked(client.post(REGISTER,json={**form,'amount':'41.00'}))
    params = {'start_period':'2026-03','end_period':'2026-03','currency':'CNY'}
    route = '/api/v1/finance/budget'
    login('reader-a')
    response = checked(client.get(route,params=params))
    rows = response.json() if response.status_code==200 else []
    login('reader-b')
    other = checked(client.get(route,params=params))
    return {'replayed_same_id':replay.json().get('id')==submitted.json()['id'],
            'conflict':conflict.status_code,'read':response.status_code,'other_empty':other.json()==[],
            'department_count':len(rows),'scope_valid':all(
                row['period']=='2026-03' and row['currency']=='CNY' and row['batch_ids']==[batch] for row in rows),
            'rows':{row['department']:{**{key:row.get(key) for key in (
                'budget','actual','variance','execution_rate','over_budget','budget_missing')},
                'registers_match':row.get('register_ids')==ids[row['department']]}
                for row in rows if row['department'] in ids}}


def backtest_result(body, metric):
    return {'method':body.get('method'),'mae':body.get('mae'),'naive_mae':body.get('naive_mae'),
            'forecast_next':body.get('forecast_next'),
            'sources':[[row['period'],row[metric]] for row in body.get('sources',[])],
            'predictions':body.get('predictions')}


def expense(client, login, batch):
    plan = {'start_period':'2026-01','end_period':'2026-04','currency':'CNY','window':2,'metric':'expense'}
    response = checked(client.post(BACKTEST,json=plan))
    if response.status_code!=200:
        return {'backtest':response.status_code}
    body = response.json()
    short = checked(client.post(BACKTEST,json={**plan,'end_period':'2026-03'})).json()
    missing = checked(client.post(BACKTEST,json={**plan,'end_period':'2026-05'}))
    login('admin-b')
    other = checked(client.post(BACKTEST,json=plan))
    return {**backtest_result(body,'expense'),'missing':missing.status_code,'foreign':other.status_code,
            'future_invariant':short.get('predictions')==body['predictions'][:1],
            'source_bound':len(body['sources'])==4 and all(
                row['batch_ids']==[batch] and row['data_kind']==['simulated'] for row in body['sources'])}


def cashflow_backtest(client, login):
    plan = {'start_period':'2026-01','end_period':'2026-04','currency':'CNY','window':2,
            'metric':'operating_cashflow'}
    source_by_id = {}
    for index, amount in enumerate(('-10.01','20.01','30.01','100.01'),1):
        source = {'period':f'2026-{index:02d}','currency':'CNY','source_reference':f'synthetic:cash-{index}',
                  'version':'fixture-v1','data_kind':'simulated','values':{'operating_cash_flow':amount}}
        registered = checked(client.post(INPUT,json=source))
        if registered.status_code!=201:
            return {'registration':registered.status_code}
        source_by_id[registered.json()['id']] = source
    ids = list(source_by_id)
    self_review = checked(client.post(f'{INPUT}/{ids[0]}/approve'))
    login('reviewer-a')
    for identifier in (ids[0],ids[2],ids[3]):
        approval = checked(client.post(f'{INPUT}/{identifier}/approve'))
        if approval.status_code!=200:
            return {'approval':approval.status_code}
    missing = checked(client.post(BACKTEST,json=plan))
    checked(client.post(f'{INPUT}/{ids[1]}/approve'))
    tested = checked(client.post(BACKTEST,json=plan))
    if tested.status_code!=200:
        return {'backtest':tested.status_code}
    body = tested.json()
    short = checked(client.post(BACKTEST,json={**plan,'end_period':'2026-03'})).json()
    login('admin-b')
    other = checked(client.post(BACKTEST,json=plan))
    login('admin-a')
    duplicate = checked(client.post(INPUT,json={**source_by_id[ids[0]],'version':'fixture-v2'}))
    if duplicate.status_code!=201:
        return {'duplicate_registration':duplicate.status_code}
    login('reviewer-a')
    checked(client.post(f"{INPUT}/{duplicate.json()['id']}/approve"))
    ambiguous = checked(client.post(BACKTEST,json=plan))

    def bound(row):
        source = source_by_id.get(row.get('source_id'))
        if source is None:
            return False
        data = json.dumps(source,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()
        return row.get('source_hash')==hashlib.sha256(data).hexdigest() and all(
            row.get(key)==source[key] for key in ('source_reference','version','currency','data_kind','period'))

    return {**backtest_result(body,'operating_cashflow'),'self_review':self_review.status_code,
            'pending_month':missing.status_code,'foreign':other.status_code,'ambiguous':ambiguous.status_code,
            'future_invariant':short.get('predictions')==body['predictions'][:1],
            'source_bound':len(body['sources'])==4 and all(bound(row) for row in body['sources'])}
