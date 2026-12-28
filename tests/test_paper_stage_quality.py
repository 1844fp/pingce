import json

import pytest

from benchmarks.yanxu.check_paper_stages import DATASET, score
from benchmarks.yanxu.audit_bilibili_manuscripts import inspect


STAGES = json.loads(DATASET.read_bytes())["stages"]


@pytest.mark.parametrize("stage", STAGES)
def test_each_stage_correct_wrong_and_absent(stage):
    reference = STAGES[stage]
    key = next(iter(reference))
    assert score({stage: reference})["stages"][stage]["status"] == "PASS"
    wrong = score({stage: {**reference, key: "错误"}})["stages"][stage]
    assert wrong["status"] == "FAIL" and wrong["wrong"] == [key]
    missing = score({})["stages"][stage]
    assert missing["status"] == "NEEDS_REVIEW" and set(missing["missing"]) == set(reference)


def test_financial_and_citation_faults():
    report = score({"valuation": {"present_value": "231", "unit": "万元"},
                    "draft": {**STAGES["draft"], "page": 3}})
    assert report["stages"]["valuation"]["wrong"] == ["present_value"]
    assert report["stages"]["draft"]["wrong"] == ["page"]
    assert report["evidence_mode"] == "synthetic" and report["release_eligible"] is False


def test_manuscript_checks_require_year_units_and_order():
    results = inspect(["2024年广告100.58430亿元，2025年广告1100.58430亿元", "2025年广告100.58430万元",
                       "低、中、高分别为1、3、2亿元", "许可费率0.5%、1%、2%。",
                       "对应结果分别为1亿元、2亿元和3亿元。"],
                      "100.58430", ["1", "2", "3"], ["1", "2", "3"])
    assert results["advertising_anchor_2025_cny_100million"]["status"] == "NEEDS_REVIEW"
    assert results["low_base_high_values_cny_100million"]["status"] == "NEEDS_REVIEW"
    assert results["alternative_royalty_scenarios"]["paragraphs_1based"] == [[4, 5]]
