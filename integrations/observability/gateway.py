"""Pure local normalization of gateway responses; never sends model requests."""
from decimal import Decimal, InvalidOperation


def gateway_status():
    return {'schema_version':'gateway-status-v1','normalizer_available':True,
            'provider_calls_enabled':False,'service_runtime_verified':False,
            'deployment_status':'NOT_LIVE_PROBED',
            'historical_verification_report':'reports/local-services-20261123.json',
            'limits':['No live probe is performed here; historical local empty-model health verification is separate evidence','Provider calls remain disabled pending verified pricing and configuration; total authorized budget is CNY 10']}


def normalize_response(response, context=None, headers=None):
    if not isinstance(response, dict):raise ValueError('response must be an object')
    context=context or {};headers={str(k).lower():v for k,v in (headers or {}).items()}
    usage=response.get('usage') if isinstance(response.get('usage'),dict) else {}
    def tokens(*names):
        for name in names:
            if name in usage:
                value=usage[name]
                return value if type(value) is int and value>=0 else None
        return None
    def detail(names,field):
        for name in names:
            row=usage.get(name)
            if isinstance(row,dict) and field in row:
                value=row[field]
                return value if type(value) is int and value>=0 else None
        return None
    incoming=tokens('input_tokens','prompt_tokens');outgoing=tokens('output_tokens','completion_tokens')
    cached=detail(('input_tokens_details','prompt_tokens_details'),'cached_tokens')
    reasoning=detail(('output_tokens_details','completion_tokens_details'),'reasoning_tokens')
    if cached is not None and incoming is not None and cached>incoming:cached=None
    if reasoning is not None and outgoing is not None and reasoning>outgoing:reasoning=None
    cost=None
    try:
        amount=headers.get('x-litellm-response-cost')
        if amount is not None and not isinstance(amount,bool):
            value=Decimal(str(amount))
            if value.is_finite() and value>=0:cost=str(value)
    except (InvalidOperation,ValueError):pass
    def identity(key):
        value=context.get(key)
        return value if isinstance(value,str) and value.strip() else None
    return {'schema_version':'gateway-observation-v1',
            **{key:identity(key) for key in ('trace_id','session_id','agent_name','parent_agent_id')},
            'call_id':headers.get('x-litellm-call-id'),
            'usage':{'input_tokens':incoming,'output_tokens':outgoing,'cache_tokens':cached,
                     'reasoning_tokens':reasoning,'total_tokens':incoming+outgoing if incoming is not None and outgoing is not None else None,
                     'cost':cost,'currency':'USD' if cost is not None else None},
            'content_exported':False,'limits':['Cached/reasoning counts are subsets, not additional tokens','Provider usage is reported evidence, not independently audited']}
