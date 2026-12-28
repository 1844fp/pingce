import json
import sys

import pytest

from scripts.judge_quality import main, read_batch, summarize


def test_empty_and_single_class():
    assert summarize([])["judge_vs_human"]["coverage"]["rate"] is None
    stats = summarize([{"id": "a", "human": False, "judge": True}])["judge_vs_human"]
    assert stats["false_accept"]["rate"] == 1
    assert stats["false_reject"]["wilson_95"] is None
    lower, upper = stats["false_accept"]["wilson_95"]
    assert lower == pytest.approx(0.20655, abs=0.00001)
    assert upper == pytest.approx(1)


@pytest.mark.parametrize("payload, message", [
    ('{"id":"a"}\n{"id":"a"}', "duplicate"),
    ('{"id":"a","human":1}', "boolean"),
])
def test_invalid_input(tmp_path, payload, message):
    path = tmp_path / "scores.jsonl"
    path.write_text(payload)
    with pytest.raises(ValueError, match=message):
        read_batch(path)


def test_cli_synthetic_drift_and_missing(tmp_path, monkeypatch, capsys):
    before, after = tmp_path / "before.jsonl", tmp_path / "after.jsonl"
    before.write_text(
        '{"id":"a","human":false,"judge":true,"judge_b":false}\n'
        '{"id":"b","human":true,"judge":false,"judge_b":true}\n'
        '{"id":"c","human":null,"judge_b":true}\n'
    )
    after.write_text(
        '{"id":"a","human":false,"judge":false,"judge_b":false}\n'
        '{"id":"b","human":true,"judge":true,"judge_b":true}\n'
    )
    monkeypatch.setattr(sys, "argv", ["judge_quality", str(before), "--compare", str(after),
                                     "--source", "synthetic"])
    main()
    result = json.loads(capsys.readouterr().out)
    assert result["source"] == "synthetic"
    assert result["release_approval"] is False
    baseline = result["baseline"]["judge_vs_human"]
    assert baseline["valid_pairs"] == 2
    assert baseline["coverage"]["rate"] == pytest.approx(2 / 3)
    assert baseline["false_accept"]["count"] == baseline["false_reject"]["count"] == 1
    assert result["rate_change"]["judge_vs_human"]["agreement"] == 1
    assert result["rate_change"]["judge_b_vs_judge"]["agreement"] == 1
