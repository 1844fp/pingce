"""Offline evidence checks for the existing bridge and file-console reader."""

import json
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

from apps.api import langfuse_bridge
from scripts.sync_langfuse_console import fetch_project, normalize_observation


def test_readback_preserves_parent_and_trace_ids_without_exporting_content():
    observation = normalize_observation({
        "id": "child-id",
        "parent_observation_id": "parent-id",
        "trace_id": "trace-id",
        "project_id": "writing-project-id",
        "input": "synthetic-private-prompt",
        "output": "synthetic-private-body",
        "metadata": {"authorization": "synthetic-private-token"},
    })

    assert observation["id"] == "child-id"
    assert observation["parent_observation_id"] == "parent-id"
    assert observation["trace_id"] == "trace-id"
    assert observation["project_id"] == "writing-project-id"
    assert "synthetic-private" not in json.dumps(observation)


def test_readback_preserves_unknown_usage_and_separates_reported_counts():
    missing = normalize_observation({})
    assert missing["usage"] == dict.fromkeys(("input", "output", "cache", "reasoning"))
    assert missing["total_cost"] is None
    assert missing["latency_seconds"] is None

    observed = normalize_observation({
        "usage_details": {"input": 12, "output": 8, "cache": 4, "reasoning": 2, "total": 20},
        "total_cost": 0,
    })
    assert observed["usage"] == {"input": 12, "output": 8, "cache": 4, "reasoning": 2}
    assert observed["total_cost"] == 0


def test_readback_failure_is_explicit_and_discards_partial_snapshot():
    get_observations = Mock(return_value=SimpleNamespace(data=[]))
    get_scores = Mock(side_effect=PermissionError("synthetic-private-token"))
    client = SimpleNamespace(api=SimpleNamespace(
        observations=SimpleNamespace(get_many=get_observations),
        scores=SimpleNamespace(get_many=get_scores),
    ))

    snapshot = fetch_project(client, "writing")

    assert snapshot["status"] == "ERROR"
    assert snapshot["error_class"] == "PermissionError"
    assert snapshot["observations"] is None
    assert snapshot["scores"] is None
    assert "synthetic-private-token" not in json.dumps(snapshot)
    assert get_observations.call_args.kwargs["request_options"]["max_retries"] == 0


def test_bridge_submission_alone_cannot_confirm_delivery_or_replace_failure():
    sample = langfuse_bridge.Sample()
    sample.state = {"status": "READY_UNVERIFIED", "connected": False}
    sample.client = Mock()
    sample.context = MagicMock()
    sample.span = Mock()
    result = {"status": "ERROR", "error_type": "TARGET_ERROR"}

    state = sample.finish(result)

    assert state == {"status": "SUBMITTED_UNCONFIRMED", "connected": False}
    assert result == {"status": "ERROR", "error_type": "TARGET_ERROR"}
    sample.span.update.assert_called_once_with(
        metadata={"evaluation_status": "ERROR", "error_type": "TARGET_ERROR"},
    )
    sample.span.score.assert_not_called()
