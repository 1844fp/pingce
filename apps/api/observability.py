"""Shared identifiers; missing usage is never zero or inferred from text."""
import importlib.metadata
from apps.api.profiles import profile


def sample_context(run_id,trace_id,case):
    value=case.get('input')
    value=value if isinstance(value,dict) else {}
    return {'trace_id':trace_id,'session_id':run_id,
            'agent_name':value.get('agent_id') if isinstance(value.get('agent_id'),str) else None,
            'parent_agent_id':value.get('parent_agent_id') if isinstance(value.get('parent_agent_id'),str) else None,
            'identity_source':'frozen_case; not independently authenticated',
            'usage':{k:None for k in ('input_tokens','output_tokens','cache_tokens','reasoning_tokens','cost','currency')},
            'usage_source':'not_observed'}


def stack_status():
    from apps.api.langfuse_bridge import config_status
    from integrations.observability.gateway import gateway_status
    from integrations.observability.evaluators import status as evaluator_status
    packages={}
    for name in ('langfuse','litellm','deepeval','ragas','pytest'):
        try:packages[name]=importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:packages[name]=None
    return {'schema_version':'agent-stack-status-v1','profile':profile(),'langfuse':config_status(),'litellm':gateway_status(),
            'evaluators':evaluator_status(),'packages':packages,'model_calls_authorized':True,
            'model_call_authorization_status':'AUTHORIZED_PENDING_PRICING_AND_CONFIGURATION',
            'provider_calls_enabled':False,'budget_status':'APPROVED','budget_limit':{'amount':'10.00','currency':'CNY','scope':'whole_real_pilot'},
            'pricing_status':'PENDING','configuration_status':'PENDING','external_connections_verified':False,
            'verification_scope':'No live probe performed by this status endpoint; historical reports are separate evidence',
            'limits':['包已安装不代表服务已运行或已连接','未自动采集业务项目所有子Agent；统一协议须业务所有者接入','不导出正文或124篇文献全文']}
