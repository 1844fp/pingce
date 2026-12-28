"""Explicit local Worker integration probe; isolated evaluation DB, no model."""
import json,os,sys,tempfile,uuid,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))

def main():
    from run import local_langfuse_environment
    folder=Path(tempfile.mkdtemp(prefix='langfuse-worker-',dir=ROOT/'work'))
    os.environ.update(EVAL_SERVICE_PROFILE='writing',EVAL_DB=str(folder/'evaluation.db'))
    os.environ.update(local_langfuse_environment('writing'))
    from apps.api import langfuse_bridge as bridge
    captured=[];original=bridge.begin_sample
    def capture(*args,**kwargs):
        sample=original(*args,**kwargs)
        if sample.span is not None:captured.append((sample.span.trace_id,sample.span.id))
        return sample
    bridge.begin_sample=capture
    from fastapi.testclient import TestClient
    from apps.api.main import app
    from apps.api.worker import work_once
    client=TestClient(app)
    prepared=client.post('/api/v1/preparations',json={'suite':'observed-workflow'})
    prepared.raise_for_status();p=prepared.json()
    response=client.post('/api/v1/runs',json={'name':'Local Langfuse worker verification',
        'dataset_id':p['dataset_id'],'target_id':p['baseline_target_id'],'max_calls':20},
        headers={'Idempotency-Key':str(uuid.uuid4())})
    response.raise_for_status();rid=response.json()['id']
    assert work_once()
    run=client.get('/api/v1/runs/'+rid).json()
    assert run['status']=='COMPLETED' and len(captured)==len(run['results'])
    from langfuse import Langfuse
    c=local_langfuse_environment('writing');prefix='EVAL_WRITING_LANGFUSE_'
    lf=Langfuse(public_key=c[prefix+'PUBLIC_KEY'],secret_key=c[prefix+'SECRET_KEY'],base_url=c[prefix+'BASE_URL'])
    verified=[];score_verified=[]
    try:
        for trace,observation in captured:
            found=False;scored=False
            for _ in range(15):
                page=lf.api.observations.get_many(trace_id=trace,fields='core',limit=50)
                found=any(row.id==observation for row in page.data)
                scores=lf.api.scores.get_many(trace_id=trace)
                scored=bool(scores.data)
                if found and scored:break
                time.sleep(1)
            verified.append(found)
            score_verified.append(scored)
    finally:lf.shutdown()
    report={'status':'VERIFIED' if all(verified) and all(score_verified) else 'READBACK_PENDING','run_id':rid,
        'samples':len(captured),'readback_verified':sum(verified),'model_calls':0,
        'score_readback_verified':sum(score_verified),
        'gate':run['summary']['gate'],'scope':'Actual worker with synthetic workflow dependencies; metadata only'}
    destination=ROOT/'reports/langfuse-worker-live-20261124.json'
    destination.write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report))
    return 0 if all(verified) and all(score_verified) else 1

if __name__=='__main__':raise SystemExit(main())
