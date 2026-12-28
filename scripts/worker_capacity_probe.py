"""Exercise the capacity of the local queue with synthetic, labelled writing and data traffic."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def peak_process_bytes():
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes
        class MemoryCounters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
                (name, ctypes.c_size_t) for name in ("PeakWorkingSetSize","WorkingSetSize",
                 "QuotaPeakPagedPoolUsage","QuotaPagedPoolUsage","QuotaPeakNonPagedPoolUsage",
                 "QuotaNonPagedPoolUsage","PagefileUsage","PeakPagefileUsage")]
        stats=MemoryCounters()
        stats.cb=ctypes.sizeof(stats)
        if ctypes.windll.psapi.GetProcessMemoryInfo(ctypes.c_void_p(-1),ctypes.byref(stats),stats.cb):
            return stats.PeakWorkingSetSize
        return None
    import resource
    peak=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak if sys.platform=="darwin" else peak*1024


def measure(directory):
    stop=threading.Event()
    peak=0
    samples=0
    def sample():
        nonlocal samples,peak
        size=0
        for path in directory.iterdir():
            try:
                if path.is_file():
                    size+=path.stat().st_size
            except FileNotFoundError:
                continue  # SQLite may remove a sidecar while it is being sampled.
        peak=max(peak,size)
        samples+=1
    def monitor():
        while not stop.wait(.01):
            sample()
    thread=threading.Thread(target=monitor,daemon=True)
    thread.start()
    baseline=peak_process_bytes()
    try:
        report=exercise(directory)
    finally:
        stop.set()
        thread.join()
    sample()
    report["resource_measurement"]={"process_starting_peak_rss_bytes":baseline,
        "process_lifetime_peak_rss_bytes":peak_process_bytes(),
        "isolated_database_directory_sampled_peak_logical_bytes":peak,
        "disk_samples":samples,"sampling_interval_ms":10}
    return report


def cases(domain, count):
    stages = ["plan","retrieve","draft","review","revise"] if domain == "writing" else ["ingest","validate"]
    return [dict(id=f"{domain}-{i}",input={"stage": stages[i%len(stages)], "row": i},
                 expected={"fixture_id": i},tags=["synthetic"]+(["edge"] if i%10==0 else []))
            for i in range(count)]


def exercise(scratch):
    os.environ.update(EVAL_DB=str(scratch/"evaluation.db"), EVAL_SERVICE_PROFILE="hub")
    from fastapi.testclient import TestClient
    from apps.api import main, worker
    if Path(main.DB).resolve() != (scratch/"evaluation.db").resolve():
        raise RuntimeError("fresh isolated process required")
    client = TestClient(main.app)

    def request(method, path, project, **kw):
        response = client.request(method, "/api/v1/"+path,headers={"X-Project": project, **kw.pop("headers",{})}, **kw)
        response.raise_for_status()
        return response.json()

    def prepare(project, n):
        dataset = request("POST","datasets",project,json={"name":project,"snapshot":"capacity-fixture-v1","cases":cases(project,n)})
        targets = {mode: request("POST","targets",project,json=dict(name=mode,revision="capacity-v1",
                       adapter="fixture",mode=mode))["id"] for mode in ("correct","regression")}
        return dataset["id"], targets

    def enqueue(project, data, key, mode="correct"):
        return request("POST","runs",project,headers={"Idempotency-Key":key},json=dict(
            dataset_id=data[0], target_id=data[1][mode], name=key))["id"]

    report = {"mode":"synthetic_queue_capacity","external_model_calls":0,"profile":"isolated hub, project-scoped",
              "scheduling":"writing jobs submitted first, existing single-worker FIFO","runs":[]}
    writing = prepare("writing",100)
    data = prepare("data",20)
    baseline = enqueue("writing",writing,"baseline")
    if enqueue("writing",writing,"baseline") != baseline:
        raise ValueError("duplicate enqueue")
    candidate = enqueue("writing",writing,"candidate","regression")
    secondary = enqueue("data",data,"secondary")
    cancelled = enqueue("writing",writing,"cancel-before-start")
    request("POST",f"runs/{cancelled}/cancel","writing")
    for project, rid, size, failures in (("writing",baseline,100,0),("writing",candidate,100,10),("data",secondary,20,0)):
        start=time.perf_counter()
        if not worker.work_once():
            raise RuntimeError("queue unexpectedly empty")
        elapsed=time.perf_counter()-start
        result=request("GET",f"runs/{rid}",project)
        rows=result["results"]
        statuses=Counter(row["status"] for row in rows)
        if (result["status"],len({r["case_id"] for r in rows}),len(rows),statuses["FAIL"],statuses["PASS"]) != (
                "COMPLETED",size,size,failures,size-failures):
            raise RuntimeError("unexpected run results")
        report["runs"].append(dict(project=project,id=rid,cases=size,statuses=statuses,
                              seconds=round(elapsed,3),cases_per_second=round(size/elapsed,2)))
    delta=request("GET","comparisons","writing",params={"baseline":baseline, "candidate":candidate})
    cancelled_run=request("GET",f"runs/{cancelled}","writing")
    isolated=client.get(f"/api/v1/runs/{baseline}",headers={"X-Project":"data"}).status_code
    if delta["new_failures"]!=10 or cancelled_run["status"]!="CANCELLED" or cancelled_run["results"] or isolated!=404:
        raise RuntimeError("comparison, cancellation or isolation failure")

    interrupted=enqueue("data",data,"interrupt")
    execute=worker.execute
    calls=0
    class SimulatedInterruption(BaseException):
        pass
    def stop_after_three(case, spec):
        nonlocal calls
        if calls==3:
            raise SimulatedInterruption()
        calls+=1
        return execute(case,spec)
    with patch.object(worker,"execute",stop_after_three):
        try:
            worker.work_once()
        except SimulatedInterruption:
            pass
    worker.recover()
    recovered=request("GET",f"runs/{interrupted}","data")
    if recovered["status"]!="ERROR" or len(recovered["results"])!=3 or worker.work_once():
        raise RuntimeError("interrupted work incorrectly resumed or incomplete evidence lost")
    source=recovered["spec"]["dataset"]
    if recovered["spec"]["target"]["adapter"]!="fixture" or not all("synthetic" in c["tags"] for c in source["cases"]):
        raise RuntimeError("controlled replay requires an isolated synthetic fixture")
    committed={r["case_id"] for r in recovered["results"]}
    remaining=[c for c in source["cases"] if c["id"] not in committed]
    subset=request("POST","datasets","data",json=dict(name="capacity-unfinished",
                   snapshot=source["snapshot"],cases=remaining))
    recovery_id=enqueue("data",(subset["id"],data[1]),"explicit-fixture-remainder")
    if not worker.work_once():
        raise RuntimeError("explicit recovery not executed")
    completed=request("GET",f"runs/{recovery_id}","data")
    ids=[r["case_id"] for r in completed["results"]]
    expected={c["id"] for c in source["cases"]}
    if (completed["status"]!="COMPLETED" or set(ids)&committed or len(set(ids))!=len(ids)
            or set(ids)|committed!=expected or any(r["status"]!="PASS" for r in completed["results"])):
        raise RuntimeError("explicit recovery missing, failed or duplicated cases")
    report.update(case_evaluations=220, unique_cases=120, detected_regressions=10,
                  cancelled_results=0, cross_project_read_status=isolated, idempotent_schedule=True,
                  interrupted_partial_results=3, interrupted_status="ERROR", automatic_replay=False)
    report["explicit_fixture_recovery"]={"source_run":interrupted,"recovery_run":recovery_id,
        "interruption_point":"before fourth local fixture invocation",
        "committed_ids":sorted(committed),"rerun_ids":sorted(ids),"combined_unique":len(expected),
        "overlap_count":0,"missing_count":0}
    report["total_persisted_case_results_including_recovery"]=220+len(committed)+len(ids)
    return report


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("new_report",type=Path)
    args=parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="capacity-fixture-",dir=ROOT/"work") as directory:
        result=measure(Path(directory))
    with args.new_report.open("x",encoding="utf-8") as out:
        json.dump(result,out,ensure_ascii=False,indent=2)
