import json
from pathlib import Path
import pytest
from benchmarks.yanxu.scorer import evaluate


ROOT = Path(__file__).resolve().parents[1] / "benchmarks/yanxu"
CASES = json.loads((ROOT/"numeric-citation-dataset.v1.json").read_bytes())["cases"]


@pytest.mark.parametrize("index,text,status", [
    (0,"正文【1】残留【132】","FAIL"),(0,"正文【1】","PASS"),
    (1,"正文【132】","PASS"),(1,"删掉引文","FAIL"),(1,"年报132页","FAIL")])
def test_exact_numeric_reference(index,text,status):
    scores=evaluate(CASES[index],{"output":{"paragraphs":[text]},"actions":[]})
    assert scores[0]["status"]==status


def test_source_missing_is_evaluator_error():
    broken={**CASES[1],"input":{"source_ids":[],"needs_review":False}}
    assert evaluate(broken,{"output":{"paragraphs":["正文【132】"]},"actions":[]})[0]["status"]=="ERROR"
