"""Dashboard test sweeps (T-169): GET /api/sweeps."""

import json

from koi.store import Store
from koi.web.server import load_project

from test_supervisor_web import call, home, web, make_repo  # noqa: F401  (fixtures)


def test_empty(web, home):
    code, body = call(f"{web}/api/sweeps")
    assert code == 200 and json.loads(body) == {"sweeps": []}


def test_latest_per_branch_with_trend(web, home):
    st = Store(load_project("webby").db_path)
    st.add_sweep("main", "aaa1111", False, ["t::a"], [], 10.0, "pytest")
    st.add_sweep("main", "bbb2222", True, [], ["t::flaky"], 12.5, "pytest")
    st.add_sweep("dev", "ccc3333", True, [], [], 3.0, "pytest")
    code, body = call(f"{web}/api/sweeps")
    assert code == 200
    by = {s["branch"]: s for s in json.loads(body)["sweeps"]}
    m = by["main"]
    assert (m["project"], m["sha"], m["ok"], m["flaky"], m["failing"], m["duration_s"]) == \
        ("webby", "bbb2222", True, ["t::flaky"], [], 12.5)
    assert [t["duration_s"] for t in m["trend"]] == [10.0, 12.5]
    assert len(by["dev"]["trend"]) == 1


def test_index_has_panel(web, home):
    code, body = call(f"{web}/")
    assert 'id="sweeps"' in body and "loadSweeps" in call(f"{web}/app.js")[1]
