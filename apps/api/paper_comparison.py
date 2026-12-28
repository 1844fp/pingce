"""Compare immutable task snapshots under an identical declared cohort."""
from apps.api.paper_metrics import Manifest, Snapshot, reconcile


def paired(before, after, supported):
    return {'before': before, 'after': after,
            'delta': after-before if supported and before is not None and after is not None else None}


def slot_map(manifest):
    slots = {task.logical_slot:(task.stage, task.agent, task.producer_stage, task.producer_role)
             for task in manifest.tasks}
    if None in slots or len(slots) != len(manifest.tasks):
        raise ValueError('missing or duplicate logical_slot')
    return slots


def compare(baseline, candidate):
    manifests, groups, complete = [], [], []
    for manifest_data, snapshot_data in (baseline,candidate):
        manifest = Manifest.model_validate(manifest_data)
        snapshot = Snapshot.model_validate(snapshot_data)
        manifests.append(manifest)
        report = reconcile(manifest,snapshot)
        groups.append({(r['stage'],r['agent']):r for r in report['stages']})
        receipts = {r.task_id:r for r in snapshot.receipts}
        coverage = {}
        for task in manifest.tasks:
            key = task.stage,task.agent
            counts = coverage.setdefault(key,{'accepted_or_terminal':0,'attempts_complete':0})
            receipt = receipts.get(task.task_id)
            if not receipt:
                continue
            final = receipt.status in ('failed','timeout','cancelled','disconnected') or (
                receipt.status=='completed' and receipt.accepted_at is not None)
            counts['accepted_or_terminal'] += final
            counts['attempts_complete'] += receipt.attempts_complete is True and receipt.status not in ('running','unverified')
        complete.append(coverage)
    old,new=manifests
    if old.version == new.version or old.evidence_mode != new.evidence_mode:
        raise ValueError('different versions and same evidence mode required')
    if not old.cohort or old.cohort != new.cohort or old.budget_cny_fen != new.budget_cny_fen:
        raise ValueError('frozen cohort or budget mismatch')
    if slot_map(old) != slot_map(new):
        raise ValueError('logical task slots or agent assignments differ')
    stages=[]
    for key,left in groups[0].items():
        right=groups[1][key]
        sides=(left,right)
        count=left['planned']
        coverage=[c[key] for c in complete]
        due=all(r['due']==count for r in sides)
        quality=due and all(c['accepted_or_terminal']==count for c in coverage)
        attempts=due and all(c['attempts_complete']==count for c in coverage)
        metrics={'completion_rate':paired(left['completion_rate'],right['completion_rate'],quality)}
        usage=[r['model_usage'] for r in sides]
        for field in ('input_tokens','output_tokens'):
            values=[r[field]['known_sum'] for r in usage]
            known=all(r[field]['known_count']==r['observed_attempts'] for r in usage)
            if attempts:
                values=[0 if r['observed_attempts']==0 else v for r,v in zip(usage,values)]
            metrics[field]=paired(*values,attempts and known)
        metrics['model_p95_ms']=paired(*(r['latency']['p95_ms'] for r in usage),
                                       attempts and all(not r['latency']['missing'] for r in usage))
        tools={}
        for name in sorted(left['tools'].keys()|right['tools'].keys()):
            records=[r['tools'].get(name,{}) for r in sides]
            tool={field:paired(*(r.get(field,{}).get('rate') for r in records),attempts)
                  for field in ('returned','success','correct')}
            tool['p95_ms']=paired(*(r.get('latency',{}).get('p95_ms') for r in records),
                                  attempts and all(r and not r['latency']['missing'] for r in records))
            tool['attempt_counts']=[r.get('attempts',0) for r in records]
            tools[name]=tool
        stages.append(dict(stage=key[0],agent=key[1],planned_slots=count,coverage=coverage,
                           metrics=metrics,tools=tools))
    return dict(baseline_version=old.version,candidate_version=new.version,cohort=old.cohort,
                evidence_mode=old.evidence_mode,release_approved=False,stages=stages)
