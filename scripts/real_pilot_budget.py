"""Single-owner reservation ledger; no network or model calls."""
import json
from decimal import Decimal
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
PATH=ROOT/'work/real-pilot-budget.json'
LOCK=ROOT/'work/real-pilot-budget.lock'

def reserve():
    # Exclusive file is deliberately retained for unknown/in-flight costs.
    with LOCK.open('x',encoding='utf-8') as handle:handle.write('single-owner-real-pilot')
    previous=json.loads(PATH.read_text()) if PATH.exists() else {'limit_cny':'10.00','reservations':[]}
    held=sum((Decimal(x['reserved_cny']) for x in previous['reservations']),Decimal(0))
    amount=Decimal('0.1')
    if held+amount>Decimal('10'):raise ValueError('budget exhausted')
    previous['reservations'].append({'reserved_cny':str(amount),'max_requests':1,'input_max_chars':4000,'output_max_tokens':2048,'worst_case_cny':'0.048384','status':'RESERVED_NOT_CALLED','price_source':'https://api-docs.deepseek.com/zh-cn/quick_start/pricing/','checked_date':'2026-11-24','peak_cny_per_million':{'uncached':'2','cached':'0.04','output':'8'},'model':'deepseek-flash','retries':0})
    PATH.write_text(json.dumps(previous,indent=2),encoding='utf-8')
    return previous
