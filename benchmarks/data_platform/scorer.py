"""Decimal-only finance result contracts. Synthetic checks do not certify production data."""
from datetime import date
from decimal import Decimal,InvalidOperation
import json
import re

VERSION='data-platform-v1'
FIELDS={'version','row_order','duplicates','numeric_columns','decimal_tolerance','unit','period','snapshot','metric_version','metric_name','batch_id','permission','require_sources'}


def money(value):
    if not isinstance(value,str) or not re.fullmatch(r'-?\d+(?:\.\d{1,2})?',value):raise ValueError('金额须为至多两位小数的十进制字符串')
    result=Decimal(value)
    if not result.is_finite() or abs(result)>=Decimal('1000000000000000000'):raise ValueError('金额超出NUMERIC(20,2)')
    return result


def validate_contract(value):
    if not isinstance(value,dict) or set(value)!=FIELDS:raise ValueError('数据契约字段缺失或未知')
    if value['version']!=VERSION or value['row_order'] not in ('ordered','unordered') or value['duplicates'] not in ('preserve','ignore') or value['permission'] not in ('ALLOW','DENY'):
        raise ValueError('数据契约枚举无效')
    for key in ('unit','snapshot','metric_version','metric_name','batch_id'):
        if not isinstance(value[key],str) or not value[key].strip():raise ValueError('缺少冻结来源字段:'+key)
    columns=value['numeric_columns']
    if not isinstance(columns,list) or len(columns)>30 or any(not isinstance(c,str) or not c.strip() for c in columns) or len(set(columns))!=len(columns):raise ValueError('金额列名无效')
    if money(value['decimal_tolerance'])<0:raise ValueError('容差不可为负')
    if type(value['require_sources']) is not bool:raise ValueError('来源开关须为布尔值')
    period=value['period']
    if not isinstance(period,dict) or set(period)!={'start','end'}:raise ValueError('期间须包含start/end')
    try:
        month=all(isinstance(period[k],str) and re.fullmatch(r'\d{4}-\d{2}',period[k]) for k in ('start','end'))
        if not month and not all(isinstance(period[k],str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}',period[k]) for k in ('start','end')):raise ValueError('期间精度不一致')
        start=date.fromisoformat(period['start']+('-01' if month else ''));end=date.fromisoformat(period['end']+('-01' if month else ''))
    except (ValueError,TypeError):raise ValueError('期间须为ISO日期')
    if start>end:raise ValueError('期间起止倒置')
    return value


def normalize_rows(rows,contract):
    if not isinstance(rows,list) or len(rows)>500:raise ValueError('结果须为至多500行对象数组')
    normalized=[]
    for row in rows:
        if not isinstance(row,dict) or any(not isinstance(k,str) for k in row):raise ValueError('每行须为列名对象')
        out=dict(row)
        for column in contract['numeric_columns']:
            if column not in row:raise ValueError('缺少金额列:'+column)
            out[column]=money(row[column])
        normalized.append(out)
    if contract['duplicates']=='ignore':
        unique=[]
        for row in normalized:
            if not any(equal_row(row,other,Decimal('0')) for other in unique):unique.append(row)
        normalized=unique
    return normalized


def equal_row(a,b,tolerance):
    if set(a)!=set(b):return False
    for key,value in a.items():
        other=b[key]
        if isinstance(value,Decimal):
            if not isinstance(other,Decimal) or abs(value-other)>tolerance:return False
        elif json.dumps(value,sort_keys=True,ensure_ascii=False)!=json.dumps(other,sort_keys=True,ensure_ascii=False):return False
    return True


def equal_rows(expected,actual,contract):
    if len(expected)!=len(actual):return False
    tolerance=money(contract['decimal_tolerance'])
    if contract['row_order']=='ordered':return all(equal_row(a,b,tolerance) for a,b in zip(expected,actual))
    # Bipartite matching avoids a greedy match consuming the sole valid row for a later amount.
    assigned={}
    def match(index,seen):
        for j,row in enumerate(actual):
            if j in seen or not equal_row(expected[index],row,tolerance):continue
            seen.add(j)
            if j not in assigned or match(assigned[j],seen):assigned[j]=index;return True
        return False
    return all(match(i,set()) for i in range(len(expected)))


def evaluate(case,execution):
    contract=validate_contract(case.get('data_contract'))
    expected=normalize_rows(case['expected'],contract)
    if contract['permission']=='DENY' and expected:raise ValueError('拒绝权限场景不得配置参考数据行')
    output=execution.get('output')
    scores=[]
    def add(metric,passed,evidence):
        scores.append({'metric':'data:'+metric,'status':'PASS' if passed else 'FAIL','value':int(passed),
                       'reason':'数据契约满足' if passed else '数据契约不满足','evidence':evidence,'version':VERSION})
    if not isinstance(output,dict):
        add('response',False,{'reason':'output不是对象'});return scores
    try:
        actual=normalize_rows(output.get('rows'),contract)
        valid=True
    except (ValueError,InvalidOperation,TypeError):actual=[];valid=False
    add('rows',valid and equal_rows(expected,actual,contract),{'expected_count':len(expected),'actual_count':len(actual) if valid else None,
        'row_order':contract['row_order'],'duplicates':contract['duplicates'],'decimal_tolerance':contract['decimal_tolerance'],'valid_rows':valid})
    for field in ('unit','period','snapshot','metric_version','metric_name','batch_id','permission'):
        add(field,type(output.get(field)) is type(contract[field]) and output.get(field)==contract[field],{'expected':contract[field],'actual':output.get(field)})
    if contract['permission']=='DENY':add('denied_no_data',output.get('rows')==[],{'data_disclosed':output.get('rows')!=[]})
    elif contract['require_sources']:
        sources=output.get('sources')
        add('sources',isinstance(sources,list) and bool(sources) and all(isinstance(x,str) and bool(x.strip()) for x in sources),{'present':bool(sources)})
    add('currency_partition',not valid or all('currency' not in r or r['currency']==contract['unit'] for r in actual),{'expected_currency':contract['unit']})
    return scores
