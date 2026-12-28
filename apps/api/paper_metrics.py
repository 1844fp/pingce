"""Reconcile a frozen task manifest with a caller's as-of evidence snapshot."""
from collections import Counter, defaultdict
from math import ceil
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictBool, model_validator

Name = Annotated[str, Field(min_length=1, max_length=200, pattern=r"\S")]
Tokens = Annotated[int, Field(ge=0, strict=True)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Task(Contract):
    task_id: Name
    stage: Name
    agent: Name
    due_at: AwareDatetime
    logical_slot: Name | None = None
    plan_id: Annotated[str, Field(pattern='^[a-f0-9]{32}$')] | None = None
    producer_stage: Name | None = None
    producer_role: Name | None = None

    @model_validator(mode="after")
    def paired_producer_fields(self):
        if (self.producer_stage is None) != (self.producer_role is None):
            raise ValueError('producer_stage and producer_role must be supplied together')
        return self


class Manifest(Contract):
    run_id: Name
    session_id: Annotated[str, Field(pattern='^[a-f0-9]{32}$')] | None = None
    version: Name
    cohort: Annotated[str, Field(pattern='^[a-f0-9]{64}$')] | None = None
    budget_cny_fen: Tokens | None = None
    evidence_mode: Literal["real", "synthetic"]
    tasks: list[Task] = Field(min_length=1, max_length=5000)


class Attempt(Contract):
    attempt_id: Name
    kind: Literal["model", "tool"]
    name: Name
    success: StrictBool | None = None
    returned: StrictBool | None = None
    correct: StrictBool | None = None
    input_tokens: Tokens | None = None
    output_tokens: Tokens | None = None
    elapsed_ms: Tokens | None = None

    @model_validator(mode="after")
    def check_kind(self):
        if self.kind == "tool" and (self.input_tokens is not None or self.output_tokens is not None):
            raise ValueError("token usage requires a model attempt")
        if self.kind == "model" and self.correct is not None:
            raise ValueError("tool correctness requires a tool attempt")
        return self


class Receipt(Contract):
    task_id: Name
    status: Literal["running", "completed", "failed", "timeout", "cancelled", "unverified",
                    "saved_needs_review", "disconnected"]
    accepted_at: AwareDatetime | None = None
    task_duration_ms: Tokens | None = None
    evidence_ref: Name | None = None
    attempts: list[Attempt] = Field(default_factory=list, max_length=5000)
    attempts_complete: StrictBool | None = None


class Snapshot(Contract):
    as_of: AwareDatetime
    receipts: list[Receipt] = Field(max_length=5000)


def unique(items, key):
    result = {}
    for item in items:
        identity = getattr(item, key)
        if identity in result and result[identity] != item:
            raise ValueError(f"conflicting {key}")
        result[identity] = item
    return result


def latency(values):
    durations = sorted(v for v in values if v is not None)
    def percentile(fraction):
        return durations[ceil(len(durations) * fraction) - 1] if durations else None
    return {"observed": len(durations), "missing": len(values)-len(durations),
            "p50_ms": percentile(.50), "p95_ms": percentile(.95)}


def reconcile(manifest, snapshot):
    tasks = unique(manifest.tasks, "task_id")
    receipts = unique(snapshot.receipts, "task_id")
    if receipts.keys() - tasks.keys():
        raise ValueError("receipt outside frozen manifest")
    groups = defaultdict(list)
    for task in tasks.values():
        groups[task.stage, task.agent].append(task)
    rows = []
    for (stage, agent), members in sorted(groups.items()):
        due = passed = missing = 0
        statuses = Counter()
        models, tools, durations = [], [], []
        for task in members:
            receipt = receipts.get(task.task_id)
            is_due = task.due_at <= snapshot.as_of
            due += is_due
            durations.append(receipt.task_duration_ms if receipt else None)
            if receipt is None:
                missing += is_due
                statuses["no_receipt"] += 1
                continue
            statuses[receipt.status] += 1
            if receipt.accepted_at is not None:
                if receipt.status != "completed" or not receipt.evidence_ref or receipt.accepted_at > snapshot.as_of:
                    raise ValueError("invalid acceptance evidence")
                passed += is_due and receipt.accepted_at <= task.due_at
            for attempt in unique(receipt.attempts, "attempt_id").values():
                (tools if attempt.kind == "tool" else models).append(attempt)
        tool_counts = {}
        for name in sorted({tool.name for tool in tools}):
            calls = [tool for tool in tools if tool.name == name]
            stats = {"attempts": len(calls)}
            stats["latency"] = latency([call.elapsed_ms for call in calls])
            for field in ("returned", "success", "correct"):
                known = [getattr(call, field) for call in calls if getattr(call, field) is not None]
                stats[field] = {"passed": sum(known), "observed": len(known), "missing": len(calls)-len(known),
                                "rate": sum(known)/len(known) if len(known)==len(calls) else None}
            tool_counts[name] = stats
        usage = {"observed_attempts": len(models)}
        usage["latency"] = latency([call.elapsed_ms for call in models])
        for field in ("input_tokens", "output_tokens"):
            known = [getattr(call, field) for call in models if getattr(call, field) is not None]
            usage[field] = {"known_sum": sum(known) if known else None, "known_count": len(known)}
        rows.append(dict(stage=stage, agent=agent, planned=len(members), due=due, on_time=passed,
                         due_without_receipt=missing, completion_rate=passed/due if due else None,
                         task_statuses=dict(statuses), tools=tool_counts, model_usage=usage,
                         task_latency=latency(durations)))
    return {"run_id": manifest.run_id, "version": manifest.version, "evidence_mode": manifest.evidence_mode,
            "as_of": snapshot.as_of.isoformat(), "stages": rows}
