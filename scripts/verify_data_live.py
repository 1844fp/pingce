"""Run on this workstation with python -B -m scripts.verify_data_live. Synthetic only."""
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from uuid import uuid4

import httpx
from integrations.eval_client import EvalClient

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT.parent / "数据中台"
WRITING = Path("E:/AI/codex/writing-site")
sys.path.insert(0, str(DATA))
from infrastructure import ai_subscription as sub
from infrastructure.ai_delivery import Catalog


@contextmanager
def local_server(directory, command, env, health):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = {k:os.environ[k] for k in ("SystemRoot","Path","TEMP","TMP","USERPROFILE") if k in os.environ} | env
    env.update(PORT=str(port), HOST="127.0.0.1", PYTHONDONTWRITEBYTECODE="1")
    proc = subprocess.Popen([s.replace("{port}",str(port)) for s in command], cwd=directory, env=env,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        with httpx.Client(trust_env=False,timeout=1) as http:
            for _ in range(160):
                if proc.poll() is not None:
                    raise RuntimeError("server startup failed")
                try:
                    if http.get(f"http://127.0.0.1:{port}"+health).is_success:
                        break
                except httpx.TransportError:
                    pass
                time.sleep(.1)
            else:
                raise RuntimeError("local readiness timed out")
        yield port
    finally:
        if proc.poll() is None:
            proc.terminate()
        proc.wait(timeout=10)


def check(folder, port, writing):
    sub.BASE = folder
    sub.WRITING = f"http://127.0.0.1:{writing}/api/v2/projects"
    sub.EVAL = f"http://127.0.0.1:{port}/api/v1"
    row = dict(id="demo", kind="evaluation", source="synthetic", prompt="one", answer="1",
               split="test", rights="synthetic", rubric="exact")
    src = folder/"synthetic.jsonl"
    src.write_text(json.dumps(row)+"\n", encoding="utf8")
    dbpath = folder/"catalog.sqlite"
    with closing(sqlite3.connect(dbpath)) as db, src.open(encoding="utf8") as source:
        version = sub.publish(db,source)
        state = {}
        real = sub.EVAL
        # A socket that cannot accept connections simulates a stopped consumer.
        with socket.socket() as blocked:
            blocked.bind(("127.0.0.1",0))
            sub.EVAL = f"http://127.0.0.1:{blocked.getsockname()[1]}/api/v1"
            first = sub.deliver(db,version,[row],{},state)
            assert set(first["errors"])=={"evaluation"},first
            assert first["delivery"]["writing"]["state"]=="ack"
        sub.EVAL = real
    with closing(sqlite3.connect(dbpath)) as db:
        restored = sub.deliver(db,version,[row],{},state)
        assert not restored["errors"],restored
        dataset = restored["delivery"]["evaluation"]["receipt"]["dataset"]
    evidence = {"b":dict(title="Synthetic",text="hello sample",locator="p1",kind="literature",level="excerpt")}
    assert sub.sync_writing(evidence,state)["changes"]["added"]==1
    url = sub.WRITING + "/" + state["project"]
    entry, = sub.call(url)["project"]["evidence"]
    assert entry["level"]=="abstract" and entry["locator"].startswith("【中台摘录，非全文】")
    sub.call(url+"/evidence-edit",{"id":entry["id"],"item":dict(evidence["b"],source="AI-DATA/b",level="fulltext")})
    assert sub.sync_writing(evidence,state)["changes"]["edited"]==1
    assert not any(sub.sync_writing(evidence,state)["changes"].values())
    assert sub.sync_writing({},state)["changes"]["removed"]==1
    with EvalClient.local(port,"ai-data-exchange") as sdk:
        sample = dict(dataset_id=dataset,case_id="demo",inputs={"instruction":"one","synthetic":True},
                      duration_ms=77,trace_id=uuid4().hex,revision="simulated")
        failed = sdk.observe(**sample,response={"output":{"answer":"wrong"}})
        assert failed["status"]=="FAIL" and failed["regression_id"]
        assert sdk.observe(**sample,response={"output":{"answer":"wrong"}})==failed
        sample.update(trace_id=uuid4().hex,revision="simulated-2")
        review = sdk.observe(**sample,response={"output":{"answer":"1"},"actions":[]})
        assert review["status"]=="NEEDS_REVIEW" and not review["release_approved"]
        assert review["metrics"]==["PASS","PASS","NEEDS_REVIEW"], review
        summary = sdk.summary()
        assert summary["received"]==2 and summary["usage_missing"]==2
    assert sub.sync_eval([row],version)["dataset"]==dataset
    trace = Catalog(dbpath).trace(failed["snapshot"],"evaluation",failed["case_id"])
    assert trace["line"]==1 and trace["manifest"]==src.name
    return dict(result="verified", scope="isolated HTTP, synthetic", model_calls=0, source=trace,
                failure_recovery=True, writing_add_repeat_remove=True, snapshot_recheck=True, summary=summary)


def main():
    if not __debug__:
        raise RuntimeError("assertions required")
    with tempfile.TemporaryDirectory(dir=ROOT/"work",prefix="infra-smoke-") as tmp:
        folder=Path(tmp)
        cfg={"EVAL_SERVICE_PROFILE":"writing","EVAL_DB":str(folder/"eval.db")}
        command=[sys.executable,"-B","-m","uvicorn","apps.api.main:app","--host","127.0.0.1",
                 "--port","{port}","--no-access-log"]
        with local_server(WRITING,[shutil.which("node"),"server.mjs"],{"WRITING_DATA_DIR":str(folder/"site")},"/") as writing:
            with local_server(ROOT,command,cfg,"/api/v1/health") as port:
                print(json.dumps(check(folder,port,writing),indent=2))


if __name__=="__main__":
    main()
