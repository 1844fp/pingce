"""Freeze real terminal failures via existing Badcase resource storage, offline."""
import json,sqlite3,hashlib
from pathlib import Path
from apps.api.regression_flow import put
ROOT=Path(__file__).resolve().parents[1]

def freeze(folder,database):
    db=sqlite3.connect(database)
    db.execute('CREATE TABLE IF NOT EXISTS resources(id TEXT PRIMARY KEY,project TEXT,kind TEXT,name TEXT,body TEXT,created REAL)')
    db.execute('CREATE TABLE IF NOT EXISTS audit_events(seq INTEGER PRIMARY KEY AUTOINCREMENT,event_id TEXT,project TEXT,action TEXT,resource_id TEXT,metadata TEXT,created REAL,previous_sha TEXT,sha256 TEXT)')
    issues=[]
    with db:
        for arm,stage,code in [('R7','proposal','writing.plan_invalid'),('R10','topic','ERR_ASSERTION')]:
            path=folder/arm/'result.json';raw=path.read_bytes();result=json.loads(raw)
            assert result['status']=='blocked' and result['stage']==stage and result['code']==code
            digest=hashlib.sha256(raw).hexdigest()
            body={'arm':arm,'stage':stage,'code':code,'source_result_sha256':digest,
                  'source_path':path.relative_to(ROOT).as_posix(),'evidence_mode':'real_receipt_offline_assertion',
                  'state':'OBSERVED','release_approved':False,
                  'attribution':'业务引用定位校验拒绝' if arm=='R7' else '业务选题候选过滤后无可用候选',
                  'limits':'确认既有失败记录，不重新执行模型，不证明根因或修复；异常类别不等同提供方失败。'}
            issue=put(db,'writing','badcase',body,arm+'-paired-v2',body)
            put(db,'writing','badcase-observation',[issue,digest],issue,dict(body,issue_id=issue))
            put(db,'writing','badcase-replay',[issue,'offline-assertion-v1'],issue,{'issue_id':issue,'state':'UNVERIFIED','offline_assertion':'CONFIRMED_ORIGINAL_FAILURE','source_result_sha256':digest,'release_approved':False})
            issues.append({'issue_id':issue,**body})
    for issue in issues:
        assert db.execute("SELECT 1 FROM resources WHERE id=? AND kind='badcase'", (issue["issue_id"],)).fetchone()
    db.close()
    return {'issues':issues,'model_calls':0,'release_approved':False,'database':str(database)}

if __name__=='__main__':
    folder=ROOT/'work/paired-live-flow-v2'
    database=ROOT/'instances/writing/paired-flow-v2-badcases.sqlite'
    result=freeze(folder,database)
    target=ROOT/'reports/paired-flow-v2-badcases.json'
    try:
        with target.open('x',encoding='utf8') as file:json.dump(result,file,ensure_ascii=False,indent=2)
    except FileExistsError:
        if json.loads(target.read_bytes()) != result:
            raise ValueError('Frozen failure report differs from the current receipts')
    print(json.dumps({'issues':len(result['issues']),'report':str(target),'model_calls':0}))
