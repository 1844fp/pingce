"""Project-scoped read-only reconciliation. No provider or evaluation calls."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3


def _sha(s):
    return hashlib.sha256(s.encode("utf8")).hexdigest()


def _read(path):
    db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA query_only=ON")
    db.execute("BEGIN")
    return db


def _count(value):
    return value if type(value) is int and value >= 0 else None


def _safe(value, pattern=r"[a-zA-Z0-9_.:-]{1,180}"):
    return value if isinstance(value, str) and re.fullmatch(pattern, value) else None


def _usage(e):
    u = e.get("usage") or {}
    a, b, total = [_count(u.get(k)) for k in ("input", "output", "total")]
    return total if total is not None else (None if a is None or b is None else a+b)


def _ledger(db, project):
    adjust = "0"
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='billing_allocations'").fetchone():
        # Positive allocations are already present in billing_lines.
        adjust = """COALESCE((SELECT SUM(a.amount_micros) FROM billing_allocations a
                     WHERE a.call_id=c.id AND a.amount_micros<0),0)"""
    query = f"""SELECT c.id,c.actual,c.reserved,c.status,d.model,b.currency,
                       b.amount_micros+{adjust} AS net
                FROM calls c LEFT JOIN model_dispatch d ON d.call_id=c.id
                LEFT JOIN billing_lines b ON b.call_id=c.id WHERE c.project=? ORDER BY c.id"""
    return {_sha(project+":"+r["id"]): r for r in db.execute(query,(project,))}


def _details(key, call, events):
    e = events[0] if len(events)==1 else {}
    link = "matched" if e else ("ambiguous" if events else "unlinked")
    governance = e.get("governance") or {}
    actual, measured = _count(call["actual"]), _usage(e)
    delta = None if actual is None or measured is None else measured - actual
    code = _safe(call["currency"],r"[A-Z]{3}")
    return dict(call_sha256=key, link=link,
                status=_safe(call["status"]), terminal=e.get("event_type"),
                task_id=_safe(e.get("task_id"),r"[a-f0-9]{32}"),
                trace_id=_safe(e.get("trace_id"),r"[a-f0-9]{32}"),
                stage=_safe(e.get("stage")), mode=_safe(e.get("evidence_mode")),
                model=_safe(call["model"]) or _safe((e.get("metering") or {}).get("model")),
                policy_version=_safe(governance.get("policy_version")),
                duration_ms=_count(governance.get("duration_ms")),
                reserved_tokens=_count(call["reserved"]), ledger_tokens=actual,
                observed_tokens=measured, delta_tokens=delta,
                currency=code, net_micros=call["net"] if code else None)


def _summary(rows):
    billed = Counter()
    for r in rows:
        if r["net_micros"] is not None:
            billed[r["currency"]] += r["net_micros"]
    times = sorted(r["duration_ms"] for r in rows if r["duration_ms"] is not None)
    actual = [r["ledger_tokens"] for r in rows if r["ledger_tokens"] is not None]
    comparable = [r["delta_tokens"] for r in rows if r["delta_tokens"] is not None]
    links = Counter(r["link"] for r in rows)
    return dict(calls=len(rows), matched=links["matched"], unlinked=links["unlinked"],
                ambiguous=links["ambiguous"], failed=sum(r["terminal"]=="failed" for r in rows),
                statuses=dict(Counter(r["status"] or "unknown" for r in rows)),
                known_tokens=sum(actual) if actual else None, usage_missing=len(rows)-len(actual),
                observed_usage_missing=sum(r["link"]=="matched" and r["observed_tokens"] is None for r in rows),
                comparable=len(comparable), token_mismatches=sum(d!=0 for d in comparable),
                net_micros=dict(billed), billing_missing=sum(r["net_micros"] is None for r in rows),
                latency_samples=len(times), p95_ms=times[math.ceil(.95*len(times))-1] if times else None)


def _evaluation(path, project, rows):
    # One workflow trace may contain multiple distinct provider calls.
    traces = {r["trace_id"] for r in rows if r["trace_id"]}
    grouped = defaultdict(list)
    with closing(_read(path)) as db:
        for record in db.execute("""SELECT body FROM resources
              WHERE project=? AND kind='live-sample-v1' AND json_valid(body)""", (project,)):
            sample = json.loads(record[0])
            if not isinstance(sample, dict):
                continue
            trace = _safe(sample.get("trace_id"), r"[0-9a-f]{32}")
            if trace in traces:
                grouped[trace].append(sample)
    statuses = ("PASS","FAIL","ERROR","NEEDS_REVIEW","SKIPPED")
    counts = dict.fromkeys((*statuses, "UNKNOWN","AMBIGUOUS"), 0)
    result = []
    for trace in sorted(traces):
        candidates = grouped[trace]
        item = candidates[0] if len(candidates)==1 else {}
        state = item.get("status")
        if len(candidates)>1:
            state = "AMBIGUOUS"
        elif (item.get("source")!="client-observed" or state not in statuses
              or not all(isinstance(item.get(k), str) and item[k].strip() for k in ("snapshot","case_id"))):
            state = "UNKNOWN"
            item = {}
        counts[state] += 1
        result.append(dict(trace_id=trace,status=state,snapshot=item.get("snapshot"),
                           case_id=item.get("case_id"),regression_id=_safe(item.get("regression_id"))))
    return dict(source="client-observed", traces=len(traces), matched=sum(counts[s] for s in statuses),
                counts=counts, rows=result)


def report(ledger_path, events_path, project, *, evaluation_path=None, eval_project=None):
    if ((evaluation_path is None)!=(eval_project is None)
            or (eval_project is not None and (not isinstance(eval_project,str) or not eval_project.strip()))):
        raise ValueError("evaluation_path and non-empty eval_project must be supplied together")
    if not isinstance(project,str) or not project.strip():
        raise ValueError("single authorized project required")
    session = _sha("yanxu-writing-session-v1\0"+project)[:32]
    matches = defaultdict(list)
    with closing(_read(ledger_path)) as db:
        calls = _ledger(db, project)
    with closing(_read(events_path)) as inbox:
        # Only terminal model events carrying a known dispatch key can be joined.
        for row in inbox.execute("""SELECT body FROM events WHERE json_valid(body)
              AND json_extract(body,'$.site')='writing' AND json_extract(body,'$.span_kind')='model'
              AND json_extract(body,'$.operation')='call_model'
              AND json_extract(body,'$.event_type') IN ('completed','failed')
              AND (json_extract(body,'$.session_id') IS NULL OR json_extract(body,'$.session_id')=?)""",
              (session,)):
            e = json.loads(row[0])
            info = e.get("governance")
            if isinstance(info,dict) and (key:=_safe(info.get("call_sha256"),r"[0-9a-f]{64}")) in calls:
                matches[key].append(e)
    rows = [_details(k,r,matches[k]) for k,r in calls.items()]
    dimensions = ("task_id","stage","model","policy_version","mode")
    groups = defaultdict(list)
    for row in rows:
        groups[tuple(row[k] for k in dimensions)].append(row)
    return dict(schema="writing-governance-report-v1",release_approved=False,
                evaluation=_evaluation(evaluation_path,eval_project,rows) if evaluation_path is not None else None,
                summary=_summary(rows), rows=rows, groups=[
                    dict(zip(dimensions,key)) | _summary(group) for key,group in groups.items()])


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("ledger","events","project"):
        parser.add_argument("--"+field,required=True)
    parser.add_argument("--evaluation-path")
    parser.add_argument("--eval-project")
    opts = parser.parse_args()
    if (opts.evaluation_path is None) != (opts.eval_project is None):
        parser.error("--evaluation-path and --eval-project must be supplied together")
    print(json.dumps(report(opts.ledger,opts.events,opts.project,evaluation_path=opts.evaluation_path,eval_project=opts.eval_project),ensure_ascii=False,indent=2))

