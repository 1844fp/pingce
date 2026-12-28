import json,sqlite3,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from run import local_langfuse_environment
from langfuse import Langfuse
def client(site):
    e=local_langfuse_environment(site);p='EVAL_'+site.upper()+'_LANGFUSE_'
    return Langfuse(public_key=e[p+'PUBLIC_KEY'],secret_key=e[p+'SECRET_KEY'],base_url=e[p+'BASE_URL'])
c=client('writing');other=client('data')
source=ROOT/'work/writing-session-jobs-7126b5eaba2141b29d66956b9084f27c/sessions-jobs-receiver-readback.json'
evidence=json.loads(source.read_text(encoding='utf-8'));db=sqlite3.connect(ROOT/'instances/writing/monitoring-events.db')
events=[json.loads(r[0]) for r in db.execute('SELECT body FROM events')];results=[];sessions={}
for batch in evidence['batches']:
    tid=batch['run_id'];local=[e for e in events if e['trace_id']==tid];sid=local[0].get('session_id')
    obs=c.api.observations.get_many(trace_id=tid,fields='core,basic,metadata',limit=100).data
    mapping=dict(db.execute('SELECT source_span_id,otel_span_id FROM exported_spans WHERE trace_id=?',(tid,)));byid={o.id:o for o in obs};checks=[]
    for start in [e for e in local if e['event_type']=='started']:
        o=byid.get(mapping.get(start['span_id']));parent=mapping.get(start['parent_span_id']) if start['parent_span_id'] else None
        terminal=[e for e in local if e['span_id']==start['span_id'] and e['event_type']!='started']
        # Langfuse v4 represents an omitted native session as an empty string.
        ok=o is not None and o.parent_observation_id==parent and (o.session_id or None)==sid and o.name==start['operation']
        if terminal and terminal[0]['event_type']=='failed':ok=ok and str(o.level)=='ERROR'
        if start['operation'] in ('job_timeout_unknown','job_recover_unknown'):ok=ok and (o.metadata or {}).get('outcome')=='UNKNOWN'
        checks.append(ok)
    results.append({'trace_id':tid,'session_id':sid,'events':len(local),'observations':len(obs),'verified':all(checks) and bool(checks)})
    if sid:sessions.setdefault(sid,set()).add(tid)
session_checks=[]
for sid,expected in sessions.items():
    obs=c.api.observations.get_many(session_id=sid,fields='core,basic',limit=1000).data
    hidden=other.api.observations.get_many(session_id=sid,fields='core,basic',limit=1000).data
    session_checks.append({'session_id':sid,'expected_traces':len(expected),'returned_traces':len({o.trace_id for o in obs}),'native_session_verified':expected<={o.trace_id for o in obs} and all(o.session_id==sid for o in obs),'data_project_observations':len(hidden)})
report={'source':str(source),'model_calls':0,'native_api':'observations v2 session_id (sessions.get removed in v4)','traces':results,'sessions':session_checks,'artifact':evidence['artifact'],'verified':all(r['verified'] for r in results) and all(s['native_session_verified'] and s['data_project_observations']==0 for s in session_checks)}
(ROOT/'reports/monitoring-sessions-jobs-live-20261125.json').write_text(json.dumps(report,indent=2),encoding='utf-8');print(json.dumps({'verified':report['verified'],'traces':len(results),'events':sum(r['events'] for r in results),'observations':sum(r['observations'] for r in results),'sessions':session_checks}));c.shutdown();other.shutdown();db.close()
