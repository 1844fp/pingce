"""Score observed outputs against frozen inputs. Never invoke a target or store its output."""
import json
import math
import os

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator

from apps.api.profiles import dataset_allowed
from apps.api.regression_flow import fingerprint, put

router = APIRouter(prefix="/api/v1/live")
KIND = "live-sample-v1"


class Sample(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    trace_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    dataset_id: str = Field(min_length=1, max_length=100)
    case_id: str = Field(min_length=1, max_length=100)
    input_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    revision: str = Field(pattern=r"^[a-zA-Z0-9_.:-]{1,80}$")
    duration_ms: int = Field(ge=0, le=86400000)
    tokens: int | None = Field(default=None, ge=0, le=10**9)
    response: dict

    @field_validator("response")
    @classmethod
    def validate_output(cls, value):
        actions = value.get("actions", [])
        if "output" not in value or not isinstance(actions, list) or not all(isinstance(x, str) for x in actions):
            raise ValueError("invalid observation")
        if len(json.dumps(value, allow_nan=False)) > 1000000:
            raise ValueError("response too large")
        return value


def prior(db, project, trace, digest):
    row = db.execute("SELECT body FROM resources WHERE id=? AND project=? AND kind=?",
                     (fingerprint([project, KIND, trace]), project, KIND)).fetchone()
    if row is None:
        return None
    body = json.loads(row[0])
    if body["digest"] != digest:
        raise HTTPException(409, "该追踪 ID 已用于另一份记录")
    return body


@router.post("/samples")
def observe(data: Sample, x_project: str = Header(min_length=1, max_length=100)):
    from apps.api import main, worker
    digest = fingerprint(data.model_dump())
    with main.connection() as db:
        previous = prior(db, x_project, data.trace_id, digest)
        if previous:
            return previous
        dataset = main.resource(db, data.dataset_id, x_project, "dataset")["body"]
    if not dataset_allowed(dataset):
        raise HTTPException(404)
    case = next((c for c in dataset["cases"] if c["id"] == data.case_id), None)
    if not case or fingerprint(case["input"]) != data.input_sha256:
        raise HTTPException(409, "题目或输入与冻结版本不符")
    if case.get("evaluation") == "data-platform-http-v1":
        raise HTTPException(422, "原生 HTTP 契约需由独立 Worker 验收")
    try:
        percent = int(os.getenv("EVAL_SAMPLE_PERCENT", "100"))
        if not 0 <= percent <= 100:
            raise ValueError()
    except ValueError:
        raise HTTPException(503, "抽样比例配置错误") from None
    selected = int(fingerprint([x_project, data.trace_id]), 16) % 100 < percent
    body = dict(data.model_dump(exclude={"response"}), digest=digest, snapshot=dataset["snapshot"],
                scorer=main.evaluator_hash(), sample_percent=percent, status="SKIPPED", metrics=[],
                regression_id=None, release_approved=False, source="client-observed")
    if selected:
        try:
            scores = worker.score(case, data.response)
            body["status"] = worker.aggregate_scores(scores)
            body["metrics"] = [s["status"] for s in scores]
        except Exception:
            body["status"] = "ERROR"
    with main.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        previous = prior(db, x_project, data.trace_id, digest)
        if previous:
            return previous
        if body["status"] == "FAIL":
            # Only the frozen reference crosses into regression. Never learn from a supplied answer.
            frozen = dict(name="在线失败回归", snapshot=dataset["snapshot"], cases=[case],
                          live_source_dataset=data.dataset_id, live_scorer=body["scorer"])
            body["regression_id"] = put(db, x_project, "dataset", ["live-v1", fingerprint(frozen)],
                                        frozen["name"], frozen)
        put(db, x_project, KIND, data.trace_id, data.trace_id, body)
    return body


@router.get("/summary")
def summary(x_project: str = Header(min_length=1, max_length=100)):
    from apps.api.main import connection
    with connection() as db:
        rows = [json.loads(r[0]) for r in db.execute(
            "SELECT body FROM resources WHERE project=? AND kind=? ORDER BY created DESC,rowid DESC LIMIT 1000",
            (x_project, KIND))]
    states = {s: sum(r["status"] == s for r in rows)
              for s in ("PASS", "FAIL", "NEEDS_REVIEW", "ERROR", "SKIPPED")}
    times = sorted(r["duration_ms"] for r in rows)
    usage = [r["tokens"] for r in rows if r["tokens"] is not None]
    return dict(received=len(rows), window_limit=1000, counts=states,
                scored=states["PASS"] + states["FAIL"] + states["NEEDS_REVIEW"],
                p95_ms=times[math.ceil(.95 * len(times))-1] if times else None,
                known_tokens=sum(usage) if usage else None, usage_missing=len(rows)-len(usage),
                regression_ids=list(dict.fromkeys(r["regression_id"] for r in rows if r["regression_id"])),
                release_approved=False)

