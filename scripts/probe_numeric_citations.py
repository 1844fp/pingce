"""Run a synthetic paper regression on the writing-only API, worker and badcase routes."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from scripts.replay_paper_rounds import serve


def run(work):
    os.environ.update(EVAL_DB=str(work/"writing.db"),EVAL_SERVICE_PROFILE="writing",
                      EVAL_WRITING_LANGFUSE_ENABLED="0",EVAL_ALLOWED_HOSTS="127.0.0.1")
    from apps.api import main,worker
    if Path(main.DB).resolve() != (work/"writing.db").resolve():
        raise RuntimeError("requires standalone isolated process")
    directory=ROOT/"benchmarks/yanxu"
    dataset_file=directory/"numeric-citation-dataset.v1.json"
    outputs_file=directory/"numeric-citation-outputs.v1.json"
    dataset=json.loads(dataset_file.read_bytes())
    outputs=json.loads(outputs_file.read_bytes())
    online=FastAPI()
    @online.post("/{version}")
    def target(version: str, payload: dict):
        # The local target receives input and case identity; it cannot see the frozen reference map.
        return {"output":{"paragraphs":outputs[version][payload["context"]["case_id"]]},"actions":[]}
    client=TestClient(main.app)
    def post(path, body, headers=None):
        response=client.post("/api/v1/"+path,json=body,headers=headers)
        response.raise_for_status()
        return response.json()
    def execute(ds,tg,name):
        run_id=post("runs",dict(dataset_id=ds,target_id=tg,name=name),{"Idempotency-Key":name})["id"]
        if not worker.work_once():
            raise RuntimeError("empty queue")
        return client.get("/api/v1/runs/"+run_id).json()
    ds=post("datasets",dataset)["id"]
    with serve(online) as service:
        targets={v:post("targets",dict(name=v,adapter="http",revision=v+"-"+hashlib.sha256(
            json.dumps(outputs[v],sort_keys=True).encode()).hexdigest()[:16],
            url=str(service.base_url.join(v))))["id"] for v in outputs}
        old=execute(ds,targets["old"],"citation-old")
        full=execute(ds,targets["candidate"],"citation-candidate")
        defects=post("runs/"+old["id"]+"/regression-dataset",{})
        issue,=defects["issue_ids"]
        replay=execute(defects["id"],targets["candidate"],"citation-issue-replay")
        verdict=post("badcases/"+issue+"/verify",dict(run_id=replay["id"],owner="offline-regression"))
    def rows(run):
        return {r["case_id"]:{"status":r["status"],"evidence":next(s["evidence"] for s in r["scores"]
                if s["metric"]=="numeric_citation_mapping")} for r in run["results"]}
    before,after=rows(old),rows(full)
    if ([before[k]["status"] for k in ("orphan-132","mapped-132")] != ["FAIL","PASS"]
            or len(after)!=2 or any(r["status"]!="PASS" for r in after.values())
            or verdict["state"]!="REGRESSION_PASSED" or verdict["release_approved"]):
        raise RuntimeError("citation regression or defect verification failed")
    return {"evidence_mode":"synthetic","external_model_calls":0,"site":"writing",
            "dataset_sha256":hashlib.sha256(dataset_file.read_bytes()).hexdigest(),
            "target_outputs_sha256":hashlib.sha256(outputs_file.read_bytes()).hexdigest(),
            "before":before,"after":after,"replay":verdict}


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("new_report",type=Path)
    args=parser.parse_args()
    with tempfile.TemporaryDirectory(dir=ROOT/"work",prefix="numeric-citation-") as directory:
        report=run(Path(directory))
    with args.new_report.open("x",encoding="utf-8") as stream:
        json.dump(report,stream,ensure_ascii=False,indent=2)
