"""Freeze the producer's coordinate denominator before it allocates a job ID."""
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import sqlite3
from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, model_validator
from apps.api.chapter_grid import GridRequest, chapter_grid
from apps.api.paper_metrics import Contract, Manifest, Name, Tokens

Digest = Annotated[str, Field(pattern="^[0-9a-f]{32}$")]


class Chapter(Contract):
    chapter_key: Digest
    chapter_index: Annotated[int, Field(strict=True, ge=1)]
    parts: Tokens


class Prospective(Contract):
    run_id: Name
    session_id: Digest
    version: Name
    stage: Literal["proposal", "draft"]
    producer_role: Name
    due_at: AwareDatetime
    evidence_mode: Literal["synthetic", "real"]
    budget_cny_fen: Tokens
    rounds: list[str]
    chapters: list[Chapter] = Field(min_length=1, max_length=5000)

    @model_validator(mode="after")
    def check_plan(self):
        indexes = [c.chapter_index for c in self.chapters]
        if indexes != list(range(1, len(indexes)+1)) or len({c.chapter_key for c in self.chapters}) != len(indexes):
            raise ValueError("chapter identities or order invalid")
        if self.rounds not in (["V1"], ["V1","R1","V2","R2","V3"]) or self.size() > 5000:
            raise ValueError("invalid chapter round schedule")
        return self

    def size(self):
        return sum(c.parts for c in self.chapters)*len(self.rounds)

    def digest(self):
        payload = ["yanxu-writing-plan-v1", self.stage, [c.model_dump() for c in self.chapters], self.rounds]
        return hashlib.sha256(json.dumps(payload, separators=(",", ":")).encode()).hexdigest()[:32]


def readonly(path):
    return sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)


def watermark(path):
    if not path.exists():
        return 0
    with closing(readonly(path)) as db:
        return db.execute("SELECT coalesce(max(rowid),0) FROM events").fetchone()[0]


def resolve(resource, cutoff, path):
    frozen = resource["body"]
    spec = Prospective.model_validate(frozen["spec"])
    created = datetime.fromtimestamp(resource["created"], timezone.utc)
    if not created < cutoff <= datetime.now(timezone.utc):
        raise ValueError("cutoff outside frozen observation window")
    mode = "business" if spec.evidence_mode == "real" else "controlled_offline"
    starts, completed, earlier = {}, {}, set()
    with closing(readonly(path)) as db:
        for rowid, raw, sha in db.execute("SELECT rowid,body,sha FROM events WHERE json_extract(body,'$.session_id')=?", (spec.session_id,)):
            event = json.loads(raw)
            if (event["source_revision"],event["evidence_mode"]) != (spec.version,mode):
                continue
            task = event.get("task_id")
            at = datetime.fromisoformat(event["occurred_at"])
            if at > cutoff:
                continue
            if sha != hashlib.sha256(raw.encode()).hexdigest():
                raise ValueError("invalid receipt digest")
            if rowid <= frozen["inbox_watermark"] or at <= created:
                earlier.add(task)
            elif event["operation"] == "task_admit":
                key = task, event["trace_id"], event["span_id"]
                if event["event_type"] == "started":
                    starts[key] = at
                elif event["event_type"] == "completed":
                    details = event["admission"]
                    if (details["stage"],details["role"]) == (spec.stage,spec.producer_role):
                        completed[key] = (at,event["event_id"],sha)
    candidates = [key for key in completed if key[0] not in earlier]
    if len(candidates) != 1:
        raise ValueError("no unique post-freeze admission")
    key, = candidates
    at, eid, sha = completed[key]
    if key not in starts or starts[key] > at:
        raise ValueError("missing post-freeze admission start")
    task_id = key[0]
    manifest = Manifest(**spec.model_dump(include={"run_id","session_id","version","evidence_mode","budget_cny_fen"}),
                        tasks=[dict(task_id=task_id, stage=spec.stage, agent=spec.producer_role,
                                    due_at=spec.due_at, plan_id=spec.digest())])
    grid = chapter_grid(manifest, GridRequest(task_id=task_id,as_of=cutoff), path)
    if grid["planned_coordinates"] != spec.size():
        raise ValueError("coordinate denominator differs from prospectively frozen plan")
    return dict(grid,prospective_id=resource["id"], frozen_at=created.isoformat(),
                admission_event_id=eid, admission_sha256=sha)
