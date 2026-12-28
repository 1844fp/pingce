"""Versioned task-snapshot metrics. Unknown evidence never becomes zero."""
from decimal import Decimal, InvalidOperation
from math import ceil, log2, isfinite
import json

VERSION = 'writing-metrics-v1'
KEYS = ('completion_rate','tool_accuracy','recall_at_k','mrr','ndcg_at_k',
        'answer_accuracy','p95_latency_ms','token_cost_per_task','adoption_rate',
        'time_saving_rate','exception_rate')


def aggregate_metrics(records, policy):
    """Each record is one complete task snapshot; see metrics plan and tests."""
    if not isinstance(records,list) or not isinstance(policy,dict):
        raise ValueError('records must be a list and policy an object')
    k = policy.get('k', 5)
    if type(k) is not int or k < 1:
        raise ValueError('k must be a positive integer')
    unique, conflicts = {}, set()
    for record in records:
        if not isinstance(record, dict) or not all(isinstance(record.get(key),str) and record[key].strip() for key in ('event_id','task_id','task_version','evidence_mode')):
            raise ValueError('record identity and evidence_mode required')
        key = (record['task_id'], record['task_version'])
        if key in unique and unique[key] != record:
            conflicts.add(key)
        unique.setdefault(key, record)
    event_ids = {}
    for key, record in unique.items():
        eid = record['event_id']
        if eid in event_ids and event_ids[eid] != key:
            conflicts.update((key, event_ids[eid]))
        event_ids[eid] = key
    strata = {}
    for mode in sorted({r['evidence_mode'] for r in unique.values()}):
        rows = [r for r in unique.values() if r['evidence_mode']==mode]
        metrics = {}
        for metric in KEYS:
            numerator, denominator, missing, excluded = 0.0, 0, 0, 0
            values, success_latencies, failed_latencies = [], [], []
            token_total, costs = 0, []
            for r in rows:
                if metric not in r.get('applicable', KEYS):
                    excluded += 1; continue
                if (r['task_id'],r['task_version']) in conflicts:
                    missing += 1; continue
                try:
                    if metric in ('completion_rate','exception_rate'):
                        if type(r['accepted']) is not bool or type(r['due']) is not bool: raise ValueError()
                        if r['accepted'] is not True or r['due'] is not True:
                            excluded += 1; continue
                        if r['status'] not in ('COMPLETED','FAILED','TIMEOUT','CANCELLED','RUNNING'):
                            raise ValueError()
                        denominator += 1
                        if metric=='completion_rate':
                            if r['status']=='COMPLETED' and type(r.get('acceptance_pass')) is not bool: raise ValueError()
                            numerator += r['status']=='COMPLETED' and r['acceptance_pass'] is True
                        else:
                            if type(r.get('had_exception')) is not bool: raise ValueError()
                            numerator += r['had_exception']
                    elif metric=='tool_accuracy':
                        if r['tool_trace_complete'] is not True: raise ValueError()
                        if not isinstance(r['tools'],list): raise ValueError()
                        attempts={}
                        for call in r['tools']:
                            if type(call.get('correct')) is not bool: raise ValueError()
                            if call['attempt_id'] in attempts and attempts[call['attempt_id']]!=call: raise ValueError()
                            attempts[call['attempt_id']]=call
                        denominator += len(attempts)
                        numerator += sum(c['correct'] for c in attempts.values())
                    elif metric in ('recall_at_k','mrr','ndcg_at_k'):
                        rag=r['rag']; grades=rag['qrels']; ranking=rag['ranking']
                        if rag['labels_complete'] is not True or any(type(v) is not int or v not in range(4) for v in grades.values()): raise ValueError()
                        if any(doc not in grades for doc in ranking): raise ValueError()
                        relevant={doc for doc,g in grades.items() if g>0}
                        if not relevant: excluded+=1; continue
                        top=ranking[:k];seen=set(); gains=[]
                        for doc in top:
                            gains.append(grades[doc] if doc not in seen else 0);seen.add(doc)
                        if metric=='recall_at_k': value=len(set(top)&relevant)/len(relevant)
                        elif metric=='mrr': value=next((1/(i+1) for i,doc in enumerate(ranking) if doc in relevant),0)
                        else:
                            dcg=sum((2**g-1)/log2(i+2) for i,g in enumerate(gains))
                            ideal=sum((2**g-1)/log2(i+2) for i,g in enumerate(sorted(grades.values(),reverse=True)[:k]))
                            value=dcg/ideal
                        numerator+=value;denominator+=1
                    elif metric=='answer_accuracy':
                        claims=r['claims']
                        if not isinstance(claims,list): raise ValueError()
                        if any(type(v) is not bool for v in claims): raise ValueError()
                        numerator+=sum(claims);denominator+=len(claims)
                    elif metric=='p95_latency_ms':
                        if r['status'] not in ('COMPLETED','FAILED','TIMEOUT','CANCELLED','RUNNING'): raise ValueError()
                        if r['status']=='RUNNING': missing+=1;continue
                        if any(type(r[t]) not in (int,float) or not isfinite(r[t]) for t in ('terminal_ms','accepted_ms')): raise ValueError()
                        duration=r['terminal_ms']-r['accepted_ms']
                        if duration<0: raise ValueError()
                        values.append(duration)
                        (success_latencies if r['status']=='COMPLETED' else failed_latencies).append(duration)
                    elif metric=='token_cost_per_task':
                        total=Decimal(0); attempts={}
                        if not isinstance(r['usage'],list): raise ValueError()
                        if not r['usage'] and r.get('no_model') is not True: raise ValueError()
                        for usage in r['usage']:
                            if usage['attempt_id'] in attempts:
                                if attempts[usage['attempt_id']]!=usage: raise ValueError()
                                continue
                            attempts[usage['attempt_id']]=usage
                            if usage['currency']!=policy['currency'] or not usage['price_version']: raise ValueError()
                            unit=Decimal(str(usage['price_unit']))
                            if not unit.is_finite() or unit<=0: raise ValueError()
                            for kind in ('input','cached','output'):
                                tokens=usage[kind+'_tokens'];price=Decimal(str(usage[kind+'_price']))
                                if type(tokens) is not int or tokens<0 or not price.is_finite() or price<0: raise ValueError()
                                total+=Decimal(tokens)*price/unit;token_total+=tokens
                        costs.append(total);denominator+=1
                    elif metric=='adoption_rate':
                        a=r['adoption']
                        if type(a['exposed']) is not bool or type(a['mature']) is not bool: raise ValueError()
                        if a['exposed'] is not True or a['mature'] is not True: excluded+=1;continue
                        if type(a['adopted']) is not bool: raise ValueError()
                        numerator+=a['adopted'];denominator+=1
                    elif metric=='time_saving_rate':
                        t=r['timing']; manual=t['manual_seconds'];assisted=t['assisted_seconds']
                        if any(type(v) not in (int,float) or not isfinite(v) for v in (manual,assisted)): raise ValueError()
                        if t['quality_equal'] is not True or manual<0 or assisted<0: raise ValueError()
                        if manual==0: excluded+=1;continue
                        numerator+=manual-assisted;denominator+=manual
                except (KeyError, TypeError, ValueError, AttributeError, InvalidOperation, ArithmeticError):
                    missing+=1
            value=None
            if metric=='p95_latency_ms':
                denominator=len(values)
                if values: value=sorted(values)[ceil(.95*len(values))-1]
            elif metric=='token_cost_per_task':
                numerator=str(sum(costs,Decimal(0)))
                if denominator: value=str(sum(costs,Decimal(0))/Decimal(denominator))
            elif denominator: value=numerator/denominator
            status='NEEDS_REVIEW' if missing else 'MEASURED' if denominator else 'NOT_APPLICABLE'
            metrics[metric]={'value':None if missing else value,'status':status,'numerator':numerator,
                'denominator':denominator,'eligible_count':len(rows)-excluded,'missing_count':missing,
                'excluded_count':excluded,'reason':'incomplete or conflicting evidence' if missing else '',
                'window':policy.get('window'),'metric_version':VERSION,'evidence_mode':mode}
            if metric=='p95_latency_ms': metrics[metric].update(success_count=len(success_latencies),failure_count=len(failed_latencies))
            if metric=='token_cost_per_task': metrics[metric].update(currency=policy.get('currency'),observed_tokens=token_total)
        strata[mode]={'metrics':metrics,'task_count':len(rows)}
    return {'schema_version':VERSION,'strata':strata,'conflicting_tasks':len(conflicts),
            'real_quality_validated':False,'limits':['Synthetic results validate arithmetic only; evidence provenance and human quality require separate review.']}
