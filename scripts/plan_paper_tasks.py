"""Build one prospective A/B paper plan. Print the manifest alone with --manifest."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from pydantic import AwareDatetime, Field, StrictInt
from apps.api.paper_metrics import Contract, Manifest, Name
from apps.api.writing_event_receiver import Stage, Slug
from typing import Literal


class Assignment(Contract):
    stage: Stage
    role: Slug


class Plan(Contract):
    run_id: Name
    version: Name
    scheme: Literal["A", "B"]
    evidence_mode: Literal["real", "synthetic"]
    chapters: list[Name] = Field(min_length=1, max_length=100)
    revision_rounds: StrictInt = Field(default=2, ge=0, le=2)
    starts_at: AwareDatetime
    deadline: AwareDatetime
    budget_cny_fen: StrictInt = Field(ge=0)
    producer_job_ids: dict[str, Name] = Field(default_factory=dict)
    session_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    cohort: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$",
                               description="Digest of frozen materials, scoring policy and role assignment for paired comparisons")
    producer_assignments: dict[str, Assignment] = Field(default_factory=dict)


def build(spec):
    spec = Plan.model_validate(spec)
    if len(set(spec.chapters)) != len(spec.chapters) or spec.deadline <= spec.starts_at:
        raise ValueError("distinct chapters and a positive time window required")
    writer, reviewer = ("deepseek", "local-codex") if spec.scheme == "A" else ("local-codex", "deepseek")
    phases = [("plan", writer), ("retrieval", writer), ("valuation", writer), ("draft", writer)]
    for round_id in range(1, spec.revision_rounds + 1):
        phases.extend([(f"review-{round_id}", reviewer), (f"revision-{round_id}", writer)])
    phases.extend([("final-review", reviewer), ("delivery", writer)])
    tasks, slots = [], {}
    for index, (stage, role) in enumerate(phases, 1):
        due = spec.starts_at + (spec.deadline - spec.starts_at) * index / len(phases)
        chapter_scoped = stage in ("draft", "retrieval") or stage.startswith(("review-", "revision-"))
        for chapter in spec.chapters if chapter_scoped else [None]:
            key = stage if chapter is None else f"{stage}/{chapter}"
            producer_id = spec.producer_job_ids.get(key)
            if spec.evidence_mode == "real" and not producer_id:
                raise ValueError(f"missing producer job ID for real manifest: {key}")
            assignment = spec.producer_assignments.get(key)
            if spec.evidence_mode == "real" and not assignment:
                raise ValueError(f"missing producer stage and role for real manifest: {key}")
            identity = producer_id or f"synthetic/{spec.run_id}/{spec.scheme}/{key}"
            task_id = hashlib.sha256(("yanxu-writing-task-v1\0" + identity).encode()).hexdigest()[:32]
            slots[key] = task_id
            task = {"stage": stage, "agent": role, "due_at": due, "task_id": task_id, "logical_slot": key}
            if assignment:
                task.update(producer_stage=assignment.stage, producer_role=assignment.role)
            tasks.append(task)
    provided = set(spec.producer_job_ids) | set(spec.producer_assignments)
    if len(set(slots.values())) != len(slots) or provided - slots.keys():
        raise ValueError("duplicate producer identity or unknown slot")
    manifest = Manifest(run_id=spec.run_id, version=spec.version, evidence_mode=spec.evidence_mode,
                        tasks=tasks, session_id=spec.session_id, budget_cny_fen=spec.budget_cny_fen,
                        cohort=spec.cohort)
    return {"manifest": manifest.model_dump(mode="json"), "budget_cny_fen": spec.budget_cny_fen,
            "budget_scope": "shared run cap; declarations require execution-side reservation",
            "binding": "producer IDs provided, pending receipt verification" if spec.producer_job_ids else "synthetic only",
            "task_slots": slots}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input_json", type=Path)
    parser.add_argument("--manifest", action="store_true")
    args = parser.parse_args()
    result = build(json.loads(args.input_json.read_bytes()))
    print(json.dumps(result["manifest"] if args.manifest else result, ensure_ascii=False, indent=2))
