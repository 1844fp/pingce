import json,sqlite3,sys,uuid
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from run import local_langfuse_environment
from langfuse import Langfuse
e=local_langfuse_environment('writing');p='EVAL_WRITING_LANGFUSE_';c=Langfuse(public_key=e[p+'PUBLIC_KEY'],secret_key=e[p+'SECRET_KEY'],base_url=e[p+'BASE_URL'])
db=sqlite3.connect(ROOT/'instances/writing/monitoring-events.db')
events=[json.loads(r[0]) for r in db.execute('SELECT body FROM events')];events=[e for e in events if e['source_revision']=='writing-quality-pilot-20261125-v1'];results=[];usage=[]
for tid in sorted({e['trace_id'] for e in events}):
    local=[e for e in events if e['trace_id']==tid];rows=c.api.observations.get_many(trace_id=tid,fields='core,basic,usage',limit=100).data;remote={o.id:o for o in rows};mapping=dict(db.execute('SELECT source_span_id,otel_span_id FROM exported_spans WHERE trace_id=?',(tid,)));checks=[]
    for start in [e for e in local if e['event_type']=='started']:
        end=next(e for e in local if e['span_id']==start['span_id'] and e['event_type']!='started');o=remote.get(mapping[start['span_id']]);parent=mapping.get(start['parent_span_id']) if start['parent_span_id'] else None
        ok=o is not None and o.parent_observation_id==parent and o.name==start['operation'] and (o.session_id or None)==start['session_id']
        if end['event_type']=='failed':ok=ok and str(o.level)=='ERROR'
        expected=end.get('usage') or {};known={k:v for k,v in expected.items() if v is not None}
        if known:
            ok=ok and all((o.usage_details or {}).get(k)==v for k,v in known.items());usage.append({'trace_id':tid,'usage':known})
        checks.append(ok)
    results.append({'trace_id':tid,'events':len(local),'observations':len(rows),'verified':all(checks) and len(rows)*2==len(local)})
report={'verified':len(events)==88 and all(r['verified'] for r in results),'traces':results,'provider_usage':usage,'actual_provider_calls':1,'complete_defense_stage':False,'semantic_quality':'NEEDS_REVIEW','extension_calls':0,'extension_status':'APPROVAL_BLOCKED_NOT_SENT','peak_estimate_cny':'0.00970','raw_content_exported':False}
path=ROOT/('reports/quality-pilot-langfuse-live-20261125-'+uuid.uuid4().hex+'.json')
with path.open('x',encoding='utf-8') as out:json.dump(report,out,indent=2)
(ROOT/'reports/quality-pilot-live-latest.json').write_text(json.dumps({'report':str(path)}),encoding='utf-8')
print(json.dumps({'report':str(path),'verified':report['verified'],'traces':len(results),'events':len(events),'observations':sum(r['observations'] for r in results),'provider_usage':usage}));c.shutdown();db.close()
