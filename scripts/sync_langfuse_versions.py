"""Explicit one-way synthetic rubric copy; never a business prompt replacement."""
import hashlib,json,sys,uuid
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from integrations.yanxu.agent_quality import catalog
from run import local_langfuse_environment
def digest(value):return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
def payload():
    items=[]
    for agent in catalog()['agents']:
        for task in agent['tasks']:
            items.append({'agent_id':agent['id'],'task_id':task,'dimensions':agent['dimensions'],'required_fields':agent['required_fields'],'evidence_mode':'synthetic_rubric','quality_status':'NEEDS_REVIEW'})
    prompt='你是评测复核员。仅依据给定证据，逐项检查任务要求、字段完整性、事实及引用支持。没有证据的项标NEEDS_REVIEW，不推算分数；合成案例不能证明真实模型质量。输出每项依据和待复核原因。此为评测提示词，不是业务写作提示词。'
    return items,prompt
def missing(exc):return getattr(exc,'status_code',None)==404
def sync(client):
    items,prompt=payload();h=digest(items);name='evaluation-rubric-'+h;pn='evaluation-review-'+digest(prompt);created={'datasets':0,'items':0,'prompts':0}
    try:dataset=client.get_dataset(name)
    except Exception as exc:
        if not missing(exc):raise
        client.create_dataset(name=name,metadata={'content_sha256':h,'scope':'synthetic evaluation rubric; no literature'})
        created['datasets']+=1;dataset=client.get_dataset(name)
    if (dataset.metadata or {}).get('content_sha256')!=h:raise ValueError('dataset hash conflict')
    existing={x.id:x for x in dataset.items}
    if created['datasets']==0 and len(existing)!=len(items):raise ValueError('existing dataset item count conflict')
    for item in items:
        iid=digest({'dataset':name,'input':item})
        if iid in existing:
            if existing[iid].input!=item or existing[iid].expected_output is not None:raise ValueError('item content conflict')
        else:
            client.create_dataset_item(dataset_name=name,id=iid,input=item,expected_output=None,metadata={'content_sha256':digest(item)})
            created['items']+=1
    try:remote=client.get_prompt(pn,version=1,cache_ttl_seconds=0,max_retries=0)
    except Exception as exc:
        if not missing(exc):raise
        remote=client.create_prompt(name=pn,prompt=prompt,type='text',labels=[],config={'scope':'evaluation_only','content_sha256':digest(prompt)})
        created['prompts']+=1
    if remote.prompt!=prompt or remote.version!=1:raise ValueError('prompt content/version conflict')
    latest=client.get_prompt(pn,label='latest',cache_ttl_seconds=0,max_retries=0)
    if latest.version!=1 or latest.prompt!=prompt:raise ValueError('prompt latest version conflict')
    verified=client.get_dataset(name)
    if len(verified.items)!=len(items):raise ValueError('dataset item count conflict')
    for row in verified.items:
        if row.id!=digest({'dataset':name,'input':row.input}) or row.input not in items or row.expected_output is not None:raise ValueError('readback conflict')
    return {'dataset_name':name,'prompt_name':pn,'item_count':len(items),'roles':len(catalog()['agents']),'created':created,'verified':True,'scope':'evaluation rubric only; not business prompt management','model_calls':0}
def main():
    from langfuse import Langfuse
    lock=ROOT/'work/langfuse-versions-sync.lock'
    handle=lock.open('x',encoding='utf-8');handle.write('single owner');handle.close()
    clients=[]
    try:
        for site in ('writing','data'):
            e=local_langfuse_environment(site);p='EVAL_'+site.upper()+'_LANGFUSE_'
            clients.append(Langfuse(public_key=e[p+'PUBLIC_KEY'],secret_key=e[p+'SECRET_KEY'],base_url='http://127.0.0.1:3300',tracing_enabled=False))
        report=sync(clients[0]);report['repeat']=sync(clients[0])['created'];isolation={}
        for kind,name in [('dataset',report['dataset_name']),('prompt',report['prompt_name'])]:
            try:
                clients[1].get_dataset(name) if kind=='dataset' else clients[1].get_prompt(name,version=1,cache_ttl_seconds=0,max_retries=0)
                isolation[kind]=False
            except Exception as exc:
                if not missing(exc):raise
                isolation[kind]=True
        report['data_project_isolation']=isolation
        immutable=ROOT/('reports/langfuse-versions-sync-'+uuid.uuid4().hex+'.json')
        with immutable.open('x',encoding='utf-8') as out:json.dump(report,out,indent=2)
        (ROOT/'reports/langfuse-versions-latest.json').write_text(json.dumps({'immutable_report':str(immutable)},indent=2),encoding='utf-8');print(json.dumps({**report,'immutable_report':str(immutable)}))
    finally:
        for c in clients:c.shutdown()
        lock.unlink()
if __name__=='__main__':main()
