from scripts.worker_capacity_probe import cases


def test_workload_has_five_writing_stages_and_ten_known_regressions():
    workload=cases("writing",100)
    assert len({c["id"] for c in workload})==100
    assert len({c["input"]["stage"] for c in workload})==5
    assert sum("edge" in c["tags"] for c in workload)==10
    assert {c["id"] for c in workload}.isdisjoint(c["id"] for c in cases("data",20))
