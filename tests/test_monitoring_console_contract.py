"""Offline checks for the data consumed by the monitoring display."""

from types import SimpleNamespace

import pytest

from scripts.sync_langfuse_console import fetch_project, normalize_observation


def test_bounded_snapshot_keeps_unresolved_parent():
    raw = {"id": "child", "trace_id": "run", "parent_observation_id": "outside-page"}
    observations = SimpleNamespace(data=[SimpleNamespace(model_dump=lambda: raw)])
    client = SimpleNamespace(api=SimpleNamespace(
        observations=SimpleNamespace(get_many=lambda **kwargs: observations),
        scores=SimpleNamespace(get_many=lambda **kwargs: SimpleNamespace(data=[])),
    ))

    snapshot = fetch_project(client, "writing")

    assert snapshot["status"] == "OK"
    assert len(snapshot["observations"]) == 1
    child = snapshot["observations"][0]
    assert child["parent_observation_id"] == "outside-page"
    assert child["end_time"] is None
    assert child["latency_seconds"] is None
    assert snapshot["scores"] == []


@pytest.mark.parametrize("end,expected", [
    ("2026-11-24T00:00:00Z", 0),
    ("2026-11-23T23:59:59Z", None),
    ("2026-11-24T00:00:01", None),
])
def test_elapsed_time_distinguishes_measured_zero_from_invalid_timestamps(end, expected):
    row = normalize_observation({
        "start_time": "2026-11-24T00:00:00Z",
        "end_time": end,
    })

    assert row["latency_seconds"] == expected
