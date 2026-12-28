"""Opt-in real localhost contract; skipped is never live verification."""
import os
import time
import uuid
from contextlib import ExitStack
from urllib.parse import urlparse
import pytest


def test_sdk_contract_available_without_network():
    pytest.importorskip('langfuse')
    from langfuse import Langfuse
    import inspect
    assert 'score_id' in inspect.signature(Langfuse.create_score).parameters
    assert 'httpx_client' in inspect.signature(Langfuse).parameters


def test_real_write_score_readback_and_project_isolation():
    if os.getenv('EVAL_LANGFUSE_LIVE_TEST')!='1':pytest.skip('explicit live opt-in required')
    from langfuse import Langfuse
    import httpx
    configs={}
    for site in ('WRITING','DATA'):
        c={k:os.getenv('EVAL_'+site+'_LANGFUSE_'+k) for k in ('BASE_URL','PUBLIC_KEY','SECRET_KEY')}
        assert all(c.values()),'both project configurations required'
        u=urlparse(c['BASE_URL'])
        assert u.hostname in ('127.0.0.1','::1') and u.scheme in ('http','https')
        assert not u.username and not u.password and u.path in ('','/')
        configs[site]=c
    assert configs['WRITING']['PUBLIC_KEY']!=configs['DATA']['PUBLIC_KEY'],'distinct projects required'
    clients=[]
    with ExitStack() as stack:
        try:
            for c in configs.values():
                transport=stack.enter_context(httpx.Client(timeout=5,trust_env=False,follow_redirects=False))
                clients.append(Langfuse(public_key=c['PUBLIC_KEY'],secret_key=c['SECRET_KEY'],base_url=c['BASE_URL'],httpx_client=transport,timeout=5))
            writer,other=clients
            score_name='offline-contract-'+uuid.uuid4().hex
            with writer.start_as_current_observation(as_type='span',name='evaluation.local.contract',metadata={'synthetic':True}) as span:
                trace_id,observation_id=span.trace_id,span.id
                span.score(name=score_name,value=1.0,data_type='NUMERIC')
            writer.flush()
            request={'max_retries':0,'timeout_in_seconds':5}
            seen_observation=False;seen_score=False
            for _ in range(10):
                observations=writer.api.observations.get_many(trace_id=trace_id,fields='core',limit=10,request_options=request)
                scores=writer.api.scores.get_many(trace_id=trace_id,name=score_name,request_options=request)
                seen_observation=any(x.id==observation_id for x in observations.data)
                seen_score=any(x.name==score_name and x.value==1.0 for x in scores.data)
                if seen_observation and seen_score:break
                time.sleep(1)
            assert seen_observation and seen_score,'submission is not confirmed readback'
            hidden=other.api.observations.get_many(trace_id=trace_id,fields='core',limit=10,request_options=request)
            assert not hidden.data,'cross-project observation leak'
        finally:
            for client in clients:
                try:client.shutdown()
                except Exception:pass
