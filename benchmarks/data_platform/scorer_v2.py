"""Version 2 adds explicit row schema, unique keys, source allowlists and reference checks."""
import copy
import json
from datetime import date
from . import scorer as v1
VERSION='data-platform-v2'


def validate_contract(value):
    if not isinstance(value,dict) or set(value)!=v1.FIELDS|{'quality'}:raise ValueError('v2数据契约字段缺失或未知')
    if value['version']!=VERSION:raise ValueError('v2评分版本不符')
    old=copy.deepcopy(value);quality=old.pop('quality');old['version']=v1.VERSION;v1.validate_contract(old)
    if not isinstance(quality,dict) or set(quality)!={'required_columns','unique_key','allowed_sources','nullable_columns'}:raise ValueError('quality字段无效')
    for key,items in quality.items():
        if not isinstance(items,list) or len(items)>50 or any(not isinstance(x,str) or not x.strip() for x in items) or len(set(items))!=len(items):raise ValueError('quality列表无效:'+key)
    if not quality['required_columns'] or not set(quality['unique_key']+quality['nullable_columns']).issubset(quality['required_columns']):raise ValueError('键与可空列必须属于必需列')
    if set(quality['unique_key'])&set(quality['nullable_columns']):raise ValueError('唯一键不能声明为可空列')
    if not set(value['numeric_columns']).issubset(quality['required_columns']):raise ValueError('金额列必须在行结构中声明')
    if value['require_sources'] and not quality['allowed_sources']:raise ValueError('必需来源必须配置允许来源ID')
    return value


def within_period(value,period):
    if not isinstance(value,str) or len(value)!=len(period['start']):return False
    try:date.fromisoformat(value+'-01' if len(value)==7 else value)
    except ValueError:return False
    return period['start']<=value<=period['end']


def row_checks(rows,contract):
    q=contract['quality'];required=set(q['required_columns']);nullable=set(q['nullable_columns'])
    schema=isinstance(rows,list) and all(isinstance(row,dict) and required.issubset(row) and all(row[k] is not None for k in required-nullable) for row in rows)
    keys=[]
    if schema and q['unique_key']:keys=[json.dumps([row[key] for key in q['unique_key']],ensure_ascii=False,sort_keys=True) for row in rows]
    unique=schema and len(keys)==len(set(keys))
    scope=schema and all(('currency' not in row or row['currency']==contract['unit']) and
        ('period' not in row or within_period(row['period'],contract['period'])) for row in rows)
    return schema,unique,scope


def validate_case(case):
    contract=validate_contract(case.get('data_contract'))
    v1.normalize_rows(case['expected'],contract)
    if not all(row_checks(case['expected'],contract)):raise ValueError('参考行结构、唯一键或币种/期间与契约冲突')
    if contract['permission']=='DENY' and case['expected']:raise ValueError('拒绝场景不得配置参考数据')
    return case


def evaluate(case,execution):
    validate_case(case)
    old=copy.deepcopy(case);old['data_contract'].pop('quality');old['data_contract']['version']=v1.VERSION
    scores=v1.evaluate(old,execution)
    for score in scores:score['version']=VERSION
    contract=case['data_contract'];output=execution.get('output');output=output if isinstance(output,dict) else {}
    checks=row_checks(output.get('rows'),contract)
    for name,passed in zip(('row_schema','unique_key','row_scope'),checks):
        scores.append({'metric':'data:'+name,'status':'PASS' if passed else 'FAIL','value':int(passed),'reason':'行结构/唯一键/范围约束满足' if passed else '行结构/唯一键/范围约束不满足','evidence':contract['quality'],'version':VERSION})
    if contract['permission']=='ALLOW' and contract['require_sources']:
        sources=output.get('sources');passed=isinstance(sources,list) and bool(sources) and all(source in contract['quality']['allowed_sources'] for source in sources)
        scores.append({'metric':'data:source_allowlist','status':'PASS' if passed else 'FAIL','value':int(passed),'reason':'来源ID属于冻结允许清单' if passed else '存在未登记或缺失的来源ID','evidence':{'allowed':contract['quality']['allowed_sources'],'trust':'source identifier contract; not independent lineage verification'},'version':VERSION})
    return scores
