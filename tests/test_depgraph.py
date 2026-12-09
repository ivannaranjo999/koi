from koi.depgraph import analyze


def T(i, deps=(), c="small", st="planned"):
    return {"id": f"T-{i:03d}", "title": f"t{i}", "status": st, "complexity": c, "depends_on": [f"T-{d:03d}" for d in deps]}


def node(r, i):
    return next(n for n in r["nodes"] if n["id"] == f"T-{i:03d}")


def test_empty():
    r = analyze([])
    assert r["nodes"] == [] and r["critical_path"] == [] and r["total_effort"] == 0


def test_chain_vs_side_branch():
    r = analyze([T(1), T(2, [1]), T(3, [2]), T(4, [1])])
    assert r["critical_path"] == ["T-001", "T-002", "T-003"]
    assert r["critical_effort"] == 3 and r["total_effort"] == 4
    assert node(r, 4)["slack"] == 1 and node(r, 3)["slack"] == 0
    assert [node(r, i)["level"] for i in (1, 2, 3, 4)] == [0, 1, 2, 1]


def test_diamond_and_weights():
    r = analyze([T(1), T(2, [1], "large"), T(3, [1], "small"), T(4, [2, 3], "medium")])
    assert r["critical_path"] == ["T-001", "T-002", "T-004"]
    assert node(r, 4)["finish"] == 7 and r["critical_effort"] == 7 and node(r, 3)["slack"] == 3


def test_unknown_complexity_weighs_two():
    assert analyze([T(1, c=None)])["total_effort"] == 2


def test_done_dep_weighs_zero_and_off_path():
    r = analyze([T(1, c="large", st="done"), T(2, [1])])
    assert r["critical_path"] == ["T-002"] and r["critical_effort"] == 1
    assert node(r, 2)["blocked_by"] == [] and not node(r, 1)["on_critical"]


def test_missing_dep():
    r = analyze([T(1, [99])])
    assert node(r, 1)["missing"] == ["T-099"] and r["critical_path"] == ["T-001"]


def test_cycle_does_not_crash():
    r = analyze([T(1, [2]), T(2, [1]), T(3, [1]), T(4)])
    assert r["cycles"] == [["T-001", "T-002"]]
    assert r["critical_path"] == ["T-004"]
    assert node(r, 3)["cyclic"] and node(r, 3)["level"] is None


def test_tie_lowest_number():
    assert analyze([T(2), T(1)])["critical_path"] == ["T-001"]
