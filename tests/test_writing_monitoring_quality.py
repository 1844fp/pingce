import json
from pathlib import Path
import subprocess

import pytest

from integrations.yanxu.agent_quality import catalog


ROOT = Path(__file__).resolve().parents[1]
MATRIX = json.loads(
    (ROOT / "benchmarks/yanxu/monitoring-cases.v1.json").read_text(encoding="utf-8-sig")
)


def test_matrix_matches_catalog_and_live_registry():
    configured = catalog()
    assert MATRIX["catalog_version"] == configured["version"]
    for route in ("website", "local_only"):
        expected = {
            agent["id"]: set(agent["tasks"])
            for agent in configured["agents"]
            if agent.get("runtime", "website") == route
        }
        assert {agent: set(tasks) for agent, tasks in MATRIX[route].items()} == expected
    assert sum(len(MATRIX[route]) for route in ("website", "local_only")) == 10
    assert sum(
        len(tasks) for route in ("website", "local_only") for tasks in MATRIX[route].values()
    ) == 17
    result = subprocess.run(
        ["node", str(ROOT / "integrations/yanxu/inspect_team.mjs")],
        cwd=ROOT, capture_output=True, encoding="utf-8", timeout=15, check=True,
    )
    actual = {agent["id"]: set(agent["tasks"]) for agent in json.loads(result.stdout)["agents"]}
    assert actual == {agent: set(tasks) for agent, tasks in MATRIX["website"].items()}


@pytest.mark.parametrize(
    "agent,task,rubric",
    [(agent, task, rubric) for route in ("website", "local_only")
     for agent, tasks in MATRIX[route].items() for task, rubric in tasks.items()],
)
def test_monitoring_baseline_requires_evidence_on_all_axes(agent, task, rubric):
    assert rubric.strip(), (agent, task)
    assert MATRIX["initial_evidence"] == dict.fromkeys(
        ("quality", "behavior", "usage"), "NOT_COLLECTED"
    )
