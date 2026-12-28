"""Execute unmodified, selected finance functions without importing the business app."""
import ast
from decimal import Decimal
import json
from pathlib import Path
import re
import sys
import importlib.util

BUSINESS=Path('E:/Codex/数据中台')
sys.dont_write_bytecode=True
if importlib.util.find_spec('sqlalchemy') is None:
    sys.path.insert(0,str(BUSINESS/'work/runtime'))
from sqlalchemy import create_engine,MetaData,Table,Column,String,Integer,Text,select


def execute(operation):
    allowed={'revenue','operating_profit','empty_period','currency_isolation','zero_revenue'}
    if operation not in allowed:raise ValueError('fixed offline operations only')
    tree=ast.parse((BUSINESS/'backend/app.py').read_bytes())
    selected=[]
    for node in tree.body:
        if isinstance(node,ast.FunctionDef) and node.name in ('money','cents','metrics'):selected.append(node)
        if isinstance(node,ast.Assign) and any(isinstance(t,ast.Name) and t.id in ('meta','batches','facts') for t in node.targets):selected.append(node)
    namespace={name:globals()[name] for name in ('Decimal','re','MetaData','Table','Column','String','Integer','Text','select')}
    exec(compile(ast.Module(body=selected,type_ignores=[]),'selected-original-finance-functions','exec'),namespace)
    if not all(name in namespace for name in ('money','cents','metrics','meta','batches','facts')):raise ValueError('business definitions unavailable')
    engine=create_engine('sqlite://')
    try:
        namespace['meta'].create_all(engine)
        bid='synthetic-batch-v1'
        with engine.begin() as connection:
            connection.execute(namespace['batches'].insert().values(id=bid,kind='simulated'))
            for index,(period,currency,category,debit,credit) in enumerate([
                ('2026-01','CNY','revenue',0,10000),('2026-01','CNY','cost',3000,0),
                ('2026-01','CNY','expense',1000,0),('2026-01','USD','revenue',0,700),
                ('2026-02','CNY','cost',200,0)]):
                connection.execute(namespace['facts'].insert().values(id=str(index),business_key=str(index),batch_id=bid,
                    period=period,currency=currency,category=category,debit_cents=debit,credit_cents=credit,payload='{}'))
        with engine.connect() as connection:
            connection.exec_driver_sql('PRAGMA query_only=ON')
            read_only=connection.exec_driver_sql('PRAGMA query_only').scalar()==1
            if not read_only:raise RuntimeError('query-only isolation unavailable')
        period='2026-03' if operation=='empty_period' else '2026-02' if operation=='zero_revenue' else '2026-01'
        currency='USD' if operation=='currency_isolation' else 'CNY'
        metric='operating_profit' if operation=='operating_profit' else 'revenue'
        actual=namespace['metrics'](engine,start=period,end=period,currency=currency)
        versions={row.get('metric_version') for row in actual}
        batch_ids={value for row in actual for value in row.get('batch_ids',[])}
        # Preserve metadata emitted by the original computation instead of manufacturing a matching version.
        version=next(iter(versions)) if len(versions)==1 else 'mixed-or-missing' if actual else '1.0'
        batch=next(iter(batch_ids)) if len(batch_ids)==1 else 'mixed-or-missing' if actual else bid
        return {'rows':[{'period':r['period'],'currency':r['currency'],'amount':r[metric]} for r in actual],
                'unit':currency,'period':{'start':period,'end':period},'snapshot':'synthetic-finance-v1',
                'metric_name':metric,'metric_version':version,'batch_id':batch,'permission':'ALLOW','sources':['synthetic:ledger'],
                'metadata_origin':'original_metrics_rows' if actual else 'empty_query_snapshot_contract',
                'business_rows':actual,'read_only_query':read_only,'synthetic':True}
    finally:engine.dispose()


if __name__=='__main__':
    value=json.load(sys.stdin)
    if set(value)!={'operation'}:raise ValueError('operation is the only accepted input')
    print(json.dumps(execute(value['operation']),ensure_ascii=False))
