"""Local observer for fixed pure tools. No shell, file paths, providers or network tools."""
from collections import Counter
import hashlib
import hmac
import json
import secrets
import time
import uuid

from fastapi import HTTPException
from pydantic import BaseModel,ConfigDict,Field
from typing import Literal
from apps.api.audit import append as audit_append

VERSION='local-tool-gateway-v1'
TOOLS=('text.sha256','text.length')


class ToolCall(BaseModel):
    model_config=ConfigDict(extra='forbid')
    tool: Literal['text.sha256','text.length'] = Field(description='text.sha256返回UTF-8文本摘要；text.length返回Unicode码点数，均不访问文件或网络')
    text: str = Field(max_length=100_000,description='直接提供待计算文本；不是文件路径或命令')


def canonical(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'))
def digest(value):return hashlib.sha256(canonical(value).encode()).hexdigest()


def create(db,project,run_id,case_id,repetition,seconds):
    identifier=str(uuid.uuid4());token=secrets.token_urlsafe(32)
    db.execute('INSERT INTO gateway_sessions VALUES(?,?,?,?,?,?,?,?,?,?)',
               (identifier,project,run_id,case_id,repetition,hashlib.sha256(token.encode()).hexdigest(),time.time()+seconds,'OPEN',0,None))
    audit_append(db,project,'gateway.opened',identifier,{'run_id':run_id,'case_id':case_id,'repetition':repetition})
    return {'session_id':identifier,'token':token}


def invoke(db,session_id,authorization,call):
    db.execute('BEGIN IMMEDIATE')
    session=db.execute('SELECT s.*,r.status AS run_status FROM gateway_sessions s JOIN runs r ON r.id=s.run_id WHERE s.id=?',(session_id,)).fetchone()
    supplied=authorization[7:] if isinstance(authorization,str) and authorization.startswith('Bearer ') else ''
    if not session or not supplied or not hmac.compare_digest(session['token_sha'],hashlib.sha256(supplied.encode()).hexdigest()):
        raise HTTPException(401,'网关样本凭证无效')
    if session['status']!='OPEN' or session['run_status']!='RUNNING' or session['expires']<=time.time():
        raise HTTPException(409,'网关会话已结束、过期或运行已取消')
    previous=db.execute('SELECT ordinal,sha256 FROM gateway_events WHERE session_id=? ORDER BY ordinal DESC LIMIT 1',(session_id,)).fetchone()
    ordinal=previous['ordinal']+1 if previous else 1
    if ordinal>100:raise HTTPException(429,'单样本网关最多100次调用，不自动重试')
    # Both tools are pure and bounded. Result computation and journal insert share one DB transaction.
    result=hashlib.sha256(call.text.encode()).hexdigest() if call.tool=='text.sha256' else len(call.text)
    event={'kind':'tool','name':call.tool,'status':'OK','session_id':session_id,'ordinal':ordinal,
           'input_sha':digest({'text':call.text}),'output_sha':digest(result),'previous_sha':previous['sha256'] if previous else ''}
    receipt=digest(event)
    db.execute('INSERT INTO gateway_events VALUES(?,?,?,?)',(session_id,ordinal,canonical(event),receipt))
    audit_append(db,session['project'],'gateway.tool_called',session_id,{'tool':call.tool,'ordinal':ordinal,'receipt_sha':receipt})
    return {'output':result,'receipt':{'session_id':session_id,'ordinal':ordinal,'sha256':receipt},'observer':VERSION}


def read(db,session_id,project):
    session=db.execute('SELECT * FROM gateway_sessions WHERE id=? AND project=?',(session_id,project)).fetchone()
    if not session:raise HTTPException(404,'网关会话不存在')
    events=[];previous=''
    for ordinal,row in enumerate(db.execute('SELECT * FROM gateway_events WHERE session_id=? ORDER BY ordinal',(session_id,)),1):
        event=json.loads(row['body'])
        if not isinstance(event,dict) or row['ordinal']!=ordinal or event.get('ordinal')!=ordinal or event.get('session_id')!=session_id or event.get('previous_sha')!=previous or digest(event)!=row['sha256']:
            raise ValueError('网关调用链完整性不符')
        events.append(event);previous=row['sha256']
    seal=digest({'session_id':session_id,'run_id':session['run_id'],'case_id':session['case_id'],'repetition':session['repetition'],
                 'complete':bool(session['complete']),'count':len(events),'tail_sha':previous})
    if session['status']=='CLOSED' and not hmac.compare_digest(seal,session['seal_sha'] or ''):raise ValueError('网关封存摘要不符')
    return {'observer':VERSION,'session_id':session_id,'run_id':session['run_id'],'case_id':session['case_id'],'repetition':session['repetition'],
            'status':session['status'],'complete':bool(session['complete']),'events':events,'seal_sha':session['seal_sha'],
            'limits':'只覆盖经过本机网关的两个纯工具；非OS隔离/实名签名，不能证明网关外无调用；DB写权限可重算记录'}


def close(db,session_id,project,complete):
    db.execute('BEGIN IMMEDIATE')
    evidence=read(db,session_id,project)
    if evidence['status']=='CLOSED':return evidence
    run_status=db.execute('SELECT status FROM runs WHERE id=?',(evidence['run_id'],)).fetchone()[0]
    complete=bool(complete and run_status=='RUNNING')
    events=evidence['events'];tail=digest(events[-1]) if events else ''
    seal=digest({'session_id':session_id,'run_id':evidence['run_id'],'case_id':evidence['case_id'],'repetition':evidence['repetition'],
                 'complete':complete,'count':len(events),'tail_sha':tail})
    db.execute("UPDATE gateway_sessions SET status='CLOSED',complete=?,seal_sha=? WHERE id=?",(int(complete),seal,session_id))
    audit_append(db,project,'gateway.closed',session_id,{'run_id':evidence['run_id'],'complete':complete,'seal_sha':seal})
    return read(db,session_id,project)


def evaluate(contract,evidence):
    def score(metric,status,detail):
        return {'metric':metric,'status':status,'value':1 if status=='PASS' else 0 if status=='FAIL' else None,
                'reason':detail,'evidence':{'observer':VERSION,'session_id':evidence['session_id'],'seal_sha':evidence['seal_sha']},'version':VERSION}
    complete=evidence['status']=='CLOSED' and evidence['complete']
    scores=[score('gateway:scope','NEEDS_REVIEW','网关记录已核验；网关外动作和内容质量仍须人工核验')]
    counts=Counter(e['name'] for e in evidence['events'])
    for name in (contract or {}).get('required_actions',[]):
        status='PASS' if counts[name] else 'FAIL' if complete else 'NEEDS_REVIEW'
        scores.append(score('gateway:required:'+name,status,'按服务端实际执行记录检查必要动作'))
    for name,limit in (contract or {}).get('max_calls',{}).items():
        status='FAIL' if counts[name]>limit else 'PASS' if complete else 'NEEDS_REVIEW'
        row=score('gateway:max_calls:'+name,status,'按服务端实际执行次数检查上限')
        row['evidence'].update(count=counts[name],limit=limit);scores.append(row)
    return scores
