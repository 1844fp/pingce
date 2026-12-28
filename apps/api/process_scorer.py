"""Deterministic checks on declared process events, never independent tool audit."""
from collections import Counter

VERSION='workflow-process-v1'


def evaluate(contract, execution):
    if not contract:
        return []
    events=execution.get('process_events')
    complete=execution.get('process_trace_complete') is True
    valid=isinstance(events,list) and len(events)<=1000
    if valid:
        for event in events:
            if not isinstance(event,dict) or event.get('kind') not in ('tool','handoff') or event.get('status') not in ('OK','ERROR'):
                valid=False;break
            keys=('name',) if event['kind']=='tool' else ('from_agent','to_agent')
            if any(not isinstance(event.get(k),str) or not event[k].strip() for k in keys):
                valid=False;break
            if event['kind']=='handoff' and not isinstance(event.get('payload'),dict):
                valid=False;break
    def item(metric,status,reason,evidence):
        return dict(metric=metric,status=status,value=1 if status=='PASS' else 0 if status=='FAIL' else None,
                    reason=reason,evidence=evidence,version=VERSION)
    scores=[item('process:evidence','NEEDS_REVIEW',
                 '目标声明的轨迹需人工核验；完整标记不等于独立采集',
                 {'trust':'target-declared','valid':valid,'declared_complete':complete})]
    if not valid:
        return scores
    tools=[e for e in events if e['kind']=='tool']
    counts=Counter(e['name'] for e in tools)
    successes={e['name'] for e in tools if e['status']=='OK'}
    for name in contract.get('required_actions',[]):
        status='PASS' if name in successes else 'FAIL' if complete else 'NEEDS_REVIEW'
        scores.append(item('process:required:'+name,status,'必要动作须有成功事件',{'action':name,'successful':name in successes}))
    for name,limit in contract.get('max_calls',{}).items():
        count=counts[name]
        status='FAIL' if count>limit else 'PASS' if complete else 'NEEDS_REVIEW'
        scores.append(item('process:max_calls:'+name,status,'调用上限统计所有尝试，含失败调用',{'action':name,'count':count,'limit':limit}))
    for rule in contract.get('handoffs',[]):
        matches=[e for e in events if e['kind']=='handoff' and e['from_agent']==rule['from_agent'] and e['to_agent']==rule['to_agent']]
        missing=[{'event_index':i,'fields':[f for f in rule['required_fields'] if f not in e['payload'] or e['payload'][f] is None or e['payload'][f]=='']}
                 for i,e in enumerate(matches)]
        # Every matching attempt must preserve the agreed fields; a later valid handoff cannot hide a broken one.
        broken=any(m['fields'] for m in missing)
        success=any(e['status']=='OK' for e in matches)
        status='FAIL' if broken else 'PASS' if success and complete else 'FAIL' if complete else 'NEEDS_REVIEW'
        scores.append(item('process:handoff:'+rule['from_agent']+'->'+rule['to_agent'],status,
                           '交接必须成功且每次都携带约定字段',{'attempts':len(matches),'missing_fields':missing,'successful':success}))
    return scores
