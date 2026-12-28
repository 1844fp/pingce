import json,sqlite3,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from run import local_langfuse_environment
from langfuse import Langfuse
final='--final' in sys.argv
source=ROOT/('work/writing-monitor-final-2192f1dcfb9e4b208078b18ed9eecdff/lifecycle-http-result.json' if final else 'work/writing-lifecycle-9a48de0b065449b19699174f95d8d251/lifecycle-http-result.json')
env=local_langfuse_environment('writing');p='EVAL_WRITING_LANGFUSE_'
c=Langfuse(public_key=env[p+'PUBLIC_KEY'],secret_key=env[p+'SECRET_KEY'],base_url=env[p+'BASE_URL'])
db=sqlite3.connect(ROOT/'instances/writing/monitoring-events.db');results=[]
for batch in json.loads(source.read_text())['batches']:
    tid=batch['run_id'];observations=c.api.observations.get_many(trace_id=tid,fields='core,basic,usage',limit=100).data
    events=[json.loads(r[0]) for r in db.execute('SELECT body FROM events') if json.loads(r[0])['trace_id']==tid]
    mapping=dict(db.execute('SELECT source_span_id,otel_span_id FROM exported_spans WHERE trace_id=?',(tid,)))
    byid={o.id:o for o in observations};checks=[]
    for e in events:
        if e['event_type']!='started':continue
        o=byid.get(mapping.get(e['span_id']));expected=mapping.get(e['parent_span_id']) if e['parent_span_id'] else None
        failed=any(x['span_id']==e['span_id'] and x['event_type']=='failed' for x in events)
        checks.append(o is not None and o.parent_observation_id==expected and o.name==e['operation'] and (not failed or str(o.level)=='ERROR'))
    results.append({'trace_id':tid,'events':len(events),'observations':len(observations),'failed_events':sum(e['event_type']=='failed' for e in events),'operations':sorted({e['operation'] for e in events}),'parent_and_operation_verified':bool(checks) and all(checks)})
report={'source':str(source),'model_calls':0,'traces':results,'verified':all(r['parent_and_operation_verified'] and r['observations']*2==r['events'] for r in results)}
(ROOT/('reports/monitoring-final-live-readback-20261125.json' if final else 'reports/lifecycle-live-readback-20261125.json')).write_text(json.dumps(report,indent=2),encoding='utf-8');print(json.dumps({'verified':report['verified'],'traces':len(results),'events':sum(r['events'] for r in results),'observations':sum(r['observations'] for r in results),'failed_events':sum(r['failed_events'] for r in results)}));c.shutdown();db.close()
