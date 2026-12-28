import hashlib
import json
import sqlite3
from contextlib import closing

import pytest

from scripts.governance_report import report


def sha(s):
    return hashlib.sha256(s.encode()).hexdigest()


P = "a"*48
OTHER = "b"*48


def event(call, project=P, duration=20, tokens=5):
    return dict(site="writing", event_type="completed", operation="call_model", span_kind="model",
                session_id=sha("yanxu-writing-session-v1\0"+project)[:32], trace_id=sha(call)[:32],
                task_id="a"*32, stage="draft", evidence_mode="controlled_offline",
                usage=dict(total=tokens,cache=1,reasoning=2),
                governance=dict(call_sha256=sha(project+":"+call),duration_ms=duration,policy_version="v1"))


def databases(tmp_path, events):
    ledger, inbox = tmp_path/"ledger", tmp_path/"inbox"
    with closing(sqlite3.connect(ledger)) as db:
        db.executescript("""
        CREATE TABLE calls(id PRIMARY KEY, project, actual, reserved, status);
        CREATE TABLE model_dispatch(call_id PRIMARY KEY, model);
        CREATE TABLE billing_lines(call_id PRIMARY KEY, currency, amount_micros);
        CREATE TABLE billing_allocations(call_id,amount_micros);
        INSERT INTO model_dispatch VALUES('one','gpt-x');
        INSERT INTO billing_lines VALUES('one','CNY',100),('two','USD',12),('foreign','CNY',4000);
        INSERT INTO billing_allocations VALUES('one',100),('one',-3);
        """)
        db.executemany("INSERT INTO calls VALUES (?,?,?,?,?)",[
            ("one",P,5,40,"completed"),("two",P,0,40,"completed"),
            ("three",P,None,40,"uncertain"),("foreign",OTHER,7,40,"completed")])
        db.commit()
    with closing(sqlite3.connect(inbox)) as db:
        db.execute("CREATE TABLE events(body)")
        db.executemany("INSERT INTO events VALUES (?)",[(json.dumps(e),) for e in events])
        db.commit()
    return ledger,inbox


def test_join_is_readonly_and_scoped(tmp_path):
    ledger,inbox=databases(tmp_path,[event("one"),event("two",duration=80,tokens=2),
                                     event("foreign",OTHER),dict(event("three"),event_type="started")])
    before=ledger.read_bytes(),inbox.read_bytes()
    result=report(ledger,inbox,P)
    assert before==(ledger.read_bytes(),inbox.read_bytes())
    assert sha("foreign")[:32] not in json.dumps(result) and P not in json.dumps(result)
    s=result["summary"]
    assert (s["calls"],s["matched"],s["usage_missing"],s["token_mismatches"])==(3,2,1,1)
    assert s["net_micros"]=={"CNY":97,"USD":12}
    assert s["p95_ms"]==80 and s["known_tokens"]==5
    assert len(result["groups"])==3 and result["release_approved"] is False
    assert report(ledger,inbox,"absent")["summary"]["known_tokens"] is None


def test_ambiguous_and_unknown(tmp_path):
    invalid=dict(event("two"),session_id=event("two",OTHER)["session_id"])
    old=event("three")
    del old["governance"]
    ledger,inbox=databases(tmp_path,[event("one"),event("one"),invalid,old])
    result=report(ledger,inbox,P)
    assert result["summary"]["matched"]==0
    assert {r["link"] for r in result["rows"]}=={"ambiguous","unlinked"}
    assert result["summary"]["p95_ms"] is None


def test_missing_database_never_created(tmp_path):
    path=tmp_path/"missing.db"
    with pytest.raises(sqlite3.OperationalError):
        report(path,path,P)
    assert not path.exists()


def test_failed_and_partial(tmp_path):
    data=event("one")
    data["usage"]={"input":2,"output":3}
    other=dict(event("two"),event_type="failed",usage=None)
    paths=databases(tmp_path,[data,other])
    s=report(*paths,P)["summary"]
    assert s["failed"]==1 and s["token_mismatches"]==0
    assert s["comparable"]==1 and s["observed_usage_missing"]==1




def test_explicit_evaluation_scope_and_trace_dedup(tmp_path):
    a,b=event("one"),event("two")
    b["trace_id"]=a["trace_id"]
    paths=databases(tmp_path,[a,b,event("three")])
    target=tmp_path/"evaluation"
    payload=dict(trace_id=a["trace_id"],case_id="test",snapshot="frozen",source="client-observed",
                 status="FAIL",regression_id="x"*10,answer="SECRET",response="SECRET")
    with closing(sqlite3.connect(target)) as db:
        db.execute("CREATE TABLE resources(project,kind,body)")
        db.executemany("INSERT INTO resources VALUES(?,?,?)",[
            ("test","live-sample-v1",json.dumps(payload)),
            ("other","live-sample-v1",json.dumps(dict(payload,status="PASS"))),
            ("test","dataset",json.dumps(dict(payload,status="PASS")))])
        db.commit()
    result=report(*paths,P,evaluation_path=target,eval_project="test")["evaluation"]
    assert (result["traces"],result["matched"])==(2,1)
    assert "SECRET" not in json.dumps(result)
    assert result["counts"]["FAIL"]==1 and result["counts"]["PASS"]==0 and result["counts"]["UNKNOWN"]==1
    failed,=[r for r in result["rows"] if r["status"]=="FAIL"]
    assert failed["snapshot"]=="frozen" and failed["case_id"]=="test" and failed["regression_id"]=="x"*10
    with closing(sqlite3.connect(target)) as db:
        db.execute("INSERT INTO resources VALUES (?,?,?)",("test","live-sample-v1",json.dumps(payload)))
        db.commit()
    result=report(*paths,P,evaluation_path=target,eval_project="test")["evaluation"]
    assert result["counts"]["AMBIGUOUS"]==1 and result["matched"]==0


@pytest.mark.parametrize("options",[{"evaluation_path":"x"},{"eval_project":"p"},
                                    {"evaluation_path":"x","eval_project":" "}])
def test_incomplete_evaluation_options(tmp_path,options):
    with pytest.raises(ValueError):
        report(*databases(tmp_path,[]),P,**options)

