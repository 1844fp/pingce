"""Run the explicit synthetic suite on the local writing site and export evidence."""
import json
import os
from pathlib import Path
import sys
import time
import urllib.request
import uuid

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from apps.api.agent_diagnostics import classify


def main():
    # Fixed loopback writing service; this script never invokes a model target.
    origin='http://127.0.0.1:8767/api/v1/'
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    def api(path,body=None):
        headers={'Content-Type':'application/json','X-Project':'default'}
        if os.getenv('EVAL_CLIENT_TOKEN'):headers['Authorization']='Bearer '+os.environ['EVAL_CLIENT_TOKEN']
        if body is not None:headers['Idempotency-Key']=str(uuid.uuid4())
        request=urllib.request.Request(origin+path,data=None if body is None else json.dumps(body).encode(),headers=headers)
        with opener.open(request,timeout=30) as response:return json.load(response)
    if api('health')['service_profile']!='writing':raise RuntimeError('Expected independent writing site')
    prepared=api('preparations',{'suite':'agents'})
    run=api('runs',{'name':'逐 Agent 全覆盖 · 合成诊断','dataset_id':prepared['dataset_id'],
                    'target_id':prepared['baseline_target_id'],'max_calls':500})
    deadline=time.monotonic()+120
    while run['status'] in ('QUEUED','RUNNING'):
        if time.monotonic()>deadline:
            api('runs/'+run['id']+'/cancel',{})
            raise TimeoutError('Diagnostic run timed out; cancellation requested')
        time.sleep(.25)
        run=api('runs/'+run['id'])
    cases={c['id']:c for c in run['spec']['dataset']['cases']}
    outcomes=[{'case_id':r['case_id'],'diagnostic':classify(cases[r['case_id']],r)} for r in run['results']]
    verified=sum(o['diagnostic']=='VERIFIED' for o in outcomes)
    report=api('runs/'+run['id']+'/report')
    report.update(diagnostics=outcomes,coverage=api('writing-agent-coverage'),
                  diagnostic_verification={'verified':verified,'total':len(cases),
                    'passed':run['status']=='COMPLETED' and run['summary']['coverage_complete'] and verified==len(cases)})
    destination=ROOT/'instances/writing/reports/agent-coverage'/run['id']
    destination.mkdir(parents=True,exist_ok=True)
    (destination/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'report':str(destination/'report.json'),'run_id':run['id'],
                      **report['diagnostic_verification'],'release_gate':run['summary']['gate']},ensure_ascii=False))
    return 0 if report['diagnostic_verification']['passed'] else 1


if __name__=='__main__':raise SystemExit(main())
