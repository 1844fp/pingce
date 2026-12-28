import copy
import pytest
from benchmarks.data_platform.scorer import evaluate,validate_contract


def sample():
    contract={'version':'data-platform-v1','row_order':'unordered','duplicates':'preserve','numeric_columns':['amount'],
        'decimal_tolerance':'0.00','unit':'CNY','period':{'start':'2026-01','end':'2026-01'},'snapshot':'synthetic-finance-v1',
        'metric_version':'1.0','metric_name':'revenue','batch_id':'synthetic-batch-v1','permission':'ALLOW','require_sources':True}
    rows=[{'currency':'CNY','amount':'100.00'},{'currency':'CNY','amount':'200.00'}]
    case={'expected':rows,'data_contract':contract}
    execution={'output':{**{k:contract[k] for k in ('unit','period','snapshot','metric_version','metric_name','batch_id','permission')},
        'rows':copy.deepcopy(rows),'sources':['synthetic:ledger']}}
    return case,execution


def passed(case,execution):return all(score['status']=='PASS' for score in evaluate(case,execution))


def test_unordered_multiset_and_ordered_modes():
    case,execution=sample();execution['output']['rows'].reverse()
    assert passed(case,execution)
    case['data_contract']['row_order']='ordered'
    assert not passed(case,execution)
    case['data_contract']['row_order']='unordered'
    execution['output']['rows'].append(execution['output']['rows'][0])
    assert not passed(case,execution)
    case['data_contract']['duplicates']='ignore'
    assert passed(case,execution)


@pytest.mark.parametrize('value',[100,100.0,True,'NaN','Infinity','1e2','1.001','1000000000000000000.00'])
def test_non_decimal_or_out_of_range_money_is_failure(value):
    case,execution=sample();execution['output']['rows'][0]['amount']=value
    assert not passed(case,execution)


def test_tolerance_matching_is_not_greedy():
    case,execution=sample();case['data_contract']['decimal_tolerance']='0.01'
    case['expected']=[{'amount':'1.01'},{'amount':'1.00'}]
    execution['output']['rows']=[{'amount':'1.00'},{'amount':'1.02'}]
    assert passed(case,execution)
    case['data_contract']['decimal_tolerance']='0.00'
    assert not passed(case,execution)


@pytest.mark.parametrize('field,value',[('unit','USD'),('snapshot','different'),('batch_id','different'),('metric_name','net_profit'),
    ('metric_version','2.0'),('permission','DENY'),('period',{'start':'2025-01','end':'2025-01'}),('sources',[])])
def test_scope_provenance_and_metric_drift_fails(field,value):
    case,execution=sample();execution['output'][field]=value
    assert not passed(case,execution)


def test_empty_and_permission_denial_require_explicit_contract():
    case,execution=sample();case['expected']=[];execution['output']['rows']=[]
    assert passed(case,execution)
    case['data_contract']['permission']='DENY';execution['output']['permission']='DENY';execution['output']['sources']=[]
    assert passed(case,execution)
    execution['output']['rows']=[{'currency':'CNY','amount':'0.00'}]
    assert not passed(case,execution)


def test_bad_reference_is_evaluator_error_not_target_failure():
    case,execution=sample();case['expected'][0]['amount']=True
    with pytest.raises(ValueError):evaluate(case,execution)
    case,execution=sample();case['data_contract']['unknown']=True
    with pytest.raises(ValueError):validate_contract(case['data_contract'])


def test_non_numeric_columns_do_not_coerce_bool_or_null():
    case,execution=sample();case['expected'][0]['flag']=1;execution['output']['rows'][0]['flag']=True
    assert not passed(case,execution)
