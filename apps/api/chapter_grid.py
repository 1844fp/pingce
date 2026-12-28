"""Match business declaration and observed model calls to frozen chapter coordinates."""
from contextlib import closing
from datetime import datetime
import hashlib
import json
import sqlite3
from apps.api.paper_inbox import AutoImportRequest, attempt_from_event
from apps.api.paper_metrics import Name,latency


class GridRequest(AutoImportRequest):
    task_id: Name


def chapter_grid(manifest, request, path):
    task = next((t for t in manifest.tasks if t.task_id==request.task_id),None)
    if not task or not task.plan_id or not manifest.session_id:
        raise ValueError('frozen task plan_id and session required')
    stage = task.producer_stage or task.stage
    mode = 'business' if manifest.evidence_mode=='real' else 'controlled_offline'
    chapters, spans, starts, coordinates = {}, {}, {}, {}
    rounds = None
    evidence = []
    admitted = False
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)) as db:
        for raw,sha in db.execute('SELECT body,sha FROM events'):
            e=json.loads(raw)
            if e.get('task_id')!=task.task_id or datetime.fromisoformat(e['occurred_at'])>request.as_of:
                continue
            if (e.get('session_id'),e['source_revision'],e['evidence_mode'])!=(manifest.session_id,manifest.version,mode):
                raise ValueError('task evidence scope mismatch')
            if hashlib.sha256(raw.encode()).hexdigest()!=sha or e['schema_version']!=1:
                raise ValueError('invalid evidence digest or version')
            if e['operation']=='task_admit' and e['event_type']=='completed':
                if admitted or (e['admission']['stage'],e['admission']['role'])!=(stage,task.producer_role or task.agent):
                    raise ValueError('conflicting admission')
                admitted=True
            elif e['operation']=='writing_plan' and e['event_type']=='completed':
                plan=e['writing_plan']
                if (plan['stage'],plan['plan_id'])!=(stage,task.plan_id) or (rounds and rounds!=plan['rounds']):
                    raise ValueError('conflicting plan')
                rounds=plan['rounds']
                chapter={field:plan[field] for field in ('chapter_key','chapter_index','parts')}
                if chapters.setdefault(chapter['chapter_index'],chapter)!=chapter:
                    raise ValueError('conflicting chapter declaration')
            elif e['span_kind']=='model' and e['operation']=='call_model':
                key=(e['trace_id'],e['span_id'])
                step=e.get('writing_step')
                if coordinates.setdefault(key,step)!=step:
                    raise ValueError('span coordinates changed')
                if e['event_type']=='started':
                    starts[key]=e['occurred_at']
                if key not in spans or spans[key]['sequence']<e['sequence']:
                    spans[key]=e
            else:
                continue
            evidence.append(dict(event_id=e['event_id'],sha256=sha))
    if not admitted or not chapters or sorted(chapters)!=list(range(1,len(chapters)+1)):
        raise ValueError('incomplete chapter plan or task admission')
    ordered=[chapters[i] for i in sorted(chapters)]
    if len({ch['chapter_key'] for ch in ordered})!=len(ordered) or rounds not in (['V1'],['V1','R1','V2','R2','V3']):
        raise ValueError('invalid chapter identities or rounds')
    payload=['yanxu-writing-plan-v1',stage,ordered,rounds]
    computed=hashlib.sha256(json.dumps(payload,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()[:32]
    if computed!=task.plan_id:
        raise ValueError('partial plan or frozen digest mismatch')
    if sum(ch['parts'] for ch in ordered)*len(rounds)>5000:
        raise ValueError('grid exceeds 5000 coordinates')
    grid={}
    for ch in ordered:
        for part in range(1,ch['parts']+1):
            for rnd in rounds:
                grid[ch['chapter_index'],part,rnd]=dict(chapter_key=ch['chapter_key'],chapter_index=ch['chapter_index'],
                                                         part=part,round=rnd,attempts=[])
    unscoped=[]
    for key,e in sorted(spans.items()):
        attempt=attempt_from_event(key,e,starts.get(key))
        step=coordinates[key]
        if step is None:
            unscoped.append(attempt)
            continue
        row=grid.get((step['chapter_index'],step['part'],step['round']))
        if not row or (step['stage'],step['plan_id'],step['chapter_key'])!=(stage,task.plan_id,row['chapter_key']):
            raise ValueError('step outside frozen plan')
        row['attempts'].append(dict(attempt,activity=step['activity']))
    for row in grid.values():
        calls=row['attempts']
        row['attempt_count']=len(calls)
        for field in ('input_tokens','output_tokens'):
            known=[call[field] for call in calls if call.get(field) is not None]
            row[field]={'known_count':len(known),'known_sum':sum(known) if known else None}
        row['latency']=latency([call.get('elapsed_ms') for call in calls])
    return dict(task_id=task.task_id,plan_id=task.plan_id,stage=stage,evidence_mode=manifest.evidence_mode,
                as_of=request.as_of.isoformat(),planned_coordinates=len(grid),
                observed_coordinates=sum(bool(row['attempts']) for row in grid.values()),accepted_coordinates=None,
                coordinates=list(grid.values()),unscoped_attempts=unscoped,source_events=sorted(evidence,key=lambda e:e['event_id']))
