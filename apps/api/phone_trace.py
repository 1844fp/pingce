"""Synthetic phone trace resources using hub project auth, transactions and audit."""
import hashlib
import json
import time
from typing import Annotated, Literal

from fastapi import Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

PROJECT = "phone-copilot"
KIND = "phone-trace-v1"
Identifier = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_.:-]{1,128}$")]
Check = Literal["version_match","evidence_present","audit_linked","trace_complete",
                "snapshot_match","price_match","audit_match","version"]


class Span(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Literal["joint","data.read","diagnosis.turn","node.route","node.diagnosis",
                  "node.facts","node.rules","call","required_clause","score","report.read","retrieve","rerank"]
    span_id: Identifier
    parent_id: Identifier | None
    duration_ms: float = Field(ge=0, allow_inf_nan=False, strict=True)
    status: Literal["OK","ERROR","UNSET","SKIPPED","DEGRADED"]


class Event(BaseModel):
    model_config = ConfigDict(extra="forbid")
    report_id: Identifier
    trace_id: Identifier
    checks: dict[Check, StrictBool] = Field(min_length=1)
    spans: list[Span] = Field(min_length=1,max_length=500)

    @model_validator(mode="after")
    def identifiers(self):
        ids = [s.span_id for s in self.spans]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate span")
        for value in ids + [s.parent_id for s in self.spans if s.parent_id] + [self.trace_id,self.report_id]:
            if value.lower().startswith(("sk-","pk-","bearer","eyj","ghp_")) or (value.isdigit() and len(value)==11):
                raise ValueError("invalid id")
        return self


def install(app, connection, audit_append, profile):
    def scope(project):
        if project != PROJECT or profile() != "hub":
            raise HTTPException(403)

    @app.post("/api/v1/phone/traces")
    def ingest(body: Event, x_project: str = Header()):
        scope(x_project)
        doc = body.model_dump()
        doc["spans"].sort(key=lambda s: s["span_id"])
        doc["score"] = {"passed": sum(body.checks.values()), "count": len(body.checks),
                        "source":"synthetic-client-checks-v1"}
        content = json.dumps(doc,sort_keys=True)
        rid = hashlib.sha256(json.dumps([KIND,body.trace_id,body.report_id]).encode()).hexdigest()
        with connection() as db:
            inserted = db.execute("INSERT OR IGNORE INTO resources VALUES(?,?,?,?,?,?)",
                (rid, PROJECT, KIND, body.report_id, content, time.time())).rowcount
            if inserted:
                audit_append(db,PROJECT,KIND+".created",rid,{"kind":KIND})
            else:
                row = db.execute("SELECT body FROM resources WHERE id=? AND project=? AND kind=?",
                                 (rid,PROJECT,KIND)).fetchone()
                if not row or row["body"] != content:
                    raise HTTPException(409)
        return {"id":rid,"duplicate":not inserted,"report_id":body.report_id,"trace_id":body.trace_id}

    @app.get("/api/v1/phone/traces")
    def lookup(report_id: Identifier, x_project: str = Header()):
        scope(x_project)
        with connection() as db:
            return [{"id":r["id"],**json.loads(r["body"])} for r in db.execute(
                "SELECT id,body FROM resources WHERE project=? AND kind=? AND name=? ORDER BY created DESC LIMIT 100",
                (PROJECT,KIND,report_id))]
