"""Replay report timestamps through OTel, explicitly marked offline simulation."""
import json,time,sys,hashlib
from pathlib import Path
from datetime import datetime
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from run import local_langfuse_environment

def main():
    import httpx
    from langfuse import Langfuse
    from opentelemetry import trace
    source=ROOT/'reports/writing-fullflow-ff90dd3f7e91428398ca7c6ca2cf6a84/report.json'
    stages=json.loads(source.read_text(encoding='utf-8'))['simulation']['stages']
    env=local_langfuse_environment('writing');prefix='EVAL_WRITING_LANGFUSE_'
    client=Langfuse(public_key=env[prefix+'PUBLIC_KEY'],secret_key=env[prefix+'SECRET_KEY'],base_url=env[prefix+'BASE_URL'])
    ns=lambda value:int(datetime.fromisoformat(value.replace('Z','+00:00')).timestamp()*1e9)
    attrs={'langfuse.observation.type':'span','langfuse.observation.metadata.replayed_from_report':True,'langfuse.observation.metadata.evidence_mode':'offline_simulation','langfuse.observation.metadata.source_sha256':hashlib.sha256(source.read_bytes()).hexdigest()}
    # SDK 5.2 has no historical start parameter; use its configured OTel tracer.
    parent=client._otel_tracer.start_span('offline-simulation.fullflow.replayed',start_time=ns(stages[0]['started_at']),attributes=attrs)
    context=trace.set_span_in_context(parent)
    tid=format(parent.get_span_context().trace_id,'032x')
    for stage in stages:
        span=client._otel_tracer.start_span('offline-simulation.'+stage['stage'],context=context,start_time=ns(stage['started_at']),attributes=attrs)
        sid=format(span.get_span_context().span_id,'016x')
        span.end(end_time=ns(stage['ended_at']))
        client.create_score(trace_id=tid,observation_id=sid,name='simulation-stage-completed',value=1.0,data_type='NUMERIC')
    parent.end(end_time=ns(stages[-1]['ended_at']));client.flush()
    report={'trace_id':tid,'evidence_mode':'offline_simulation_replayed','source':str(source),'real_model_calls':0,'verified':False}
    for _ in range(15):
        obs=client.api.observations.get_many(trace_id=tid,fields='core,basic',limit=50)
        scores=client.api.scores.get_many(trace_id=tid,limit=50)
        report.update(observations=len(obs.data),scores=len(scores.data))
        if len(obs.data)==8 and len(scores.data)==7:report['verified']=True;break
        time.sleep(2)
    client.shutdown()
    (ROOT/'reports/fullflow-langfuse-replay.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report))

if __name__=='__main__':main()
