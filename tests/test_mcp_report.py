"""MCP report and `koi mcp usage` (T-373)."""

import json
from types import SimpleNamespace

from koi import mcp_report, mcp_usage_cli
from koi.store import Store


def seed(store, ticket, stage, calls, *, cost=1.0, schema=100, turns=10, server="docs", tool="search", errors=0, res=50):
    rid = store.add_run(ticket, stage, "m")
    store.db.execute("UPDATE runs SET cost_usd=?, input_tokens=1000, cache_read_tokens=0 WHERE id=?", (cost, rid))
    store.db.commit()
    store.add_mcp_run(rid, ticket, stage, server, schema)
    store.set_mcp_turns(rid, turns)
    if calls:
        store.add_mcp_calls(rid, [(server, tool, calls, errors, res * calls, None)])
    return rid


def test_totals_and_period(tmp_path):
    st = Store(tmp_path / "k.db")
    r1 = seed(st, "T-1", "build", 4, errors=1)
    seed(st, "T-2", "build", 0)
    old = seed(st, "T-3", "build", 9)
    st.db.execute("UPDATE mcp_run SET ts='2020-01-01T00:00:00+00:00' WHERE run_id=?", (old,))
    st.db.commit()
    rep = mcp_report.report(st, "2021-01-01")
    s = rep["servers"][0]
    assert (s["runs"], s["used_runs"], s["calls"], s["errors"]) == (2, 1, 4, 1)
    assert s["error_rate"] == 0.25 and s["avg_result_tokens"] == 50 and s["fixed_tokens"] == 2000
    assert s["est_tokens"] == 200 + 2000 and s["schema_tokens_per_run"] == 100
    assert rep["tickets"][0]["ticket_id"] == "T-1"
    assert rep["tools"][0]["tool"] == "search"
    assert mcp_report.report(st, "2021-01-01", ticket="T-2")["totals"]["calls"] == 0
    assert mcp_report.run_detail(st, r1)["servers"][0]["fixed_tokens"] == 1000


def test_usd_share_capped(tmp_path):
    st = Store(tmp_path / "k.db")
    seed(st, "T-1", "build", 1, cost=2.0, schema=5000, turns=10)  # 50000 tokens > 1000 input
    s = mcp_report.report(st, "2000-01-01")["servers"][0]
    assert s["est_usd"] == 2.0
    seed(st, "T-2", "build", 0, cost=0.0)
    assert mcp_report.report(st, "2000-01-01", ticket="T-2")["totals"]["est_usd"] == 0


def test_unused_hints(tmp_path):
    st = Store(tmp_path / "k.db")
    for i in range(20):
        rid = seed(st, f"T-{i}", "build", 0, server="docs")
        st.add_mcp_run(rid, f"T-{i}", "build", "gh", 100)
        st.set_mcp_turns(rid, 10)
        if i < 5:
            st.add_mcp_calls(rid, [("gh", "x", 1, 0, 5, None)])
    for i in range(3):
        seed(st, f"T-x{i}", "test", 0, server="docs")
    hints = mcp_report.unused(st)
    assert [(h["stage"], h["server"], h["used"], h["runs"], h["tokens_per_run"]) for h in hints] == \
        [("build", "docs", 0, 20, 1000)]
    assert "koi mcp assign build" in hints[0]["text"]


def test_unused_skips_removed_server(tmp_path):
    st = Store(tmp_path / "k.db")
    for i in range(20):
        rid = seed(st, f"T-{i}", "build", 0, server="docs")
        st.add_mcp_run(rid, f"T-{i}", "build", "gh", 100)
        st.add_mcp_calls(rid, [("gh", "x", 1, 0, 5, None)])
    assert [h["server"] for h in mcp_report.unused(st)] == ["docs"]
    for i in range(10):  # docs removed from build: later runs only enable gh
        rid = seed(st, f"T-n{i}", "build", 1, server="gh")
    assert mcp_report.unused(st) == []
    assert st.mcp_stages() == ["build"]


def test_cost_lines(tmp_path):
    st = Store(tmp_path / "k.db")
    assert mcp_report.cost_lines(st, "2000-01-01") == []
    seed(st, "T-1", "build", 2)
    lines = mcp_report.cost_lines(st, "2000-01-01")
    assert lines[0].startswith("MCP (estimated): 2 calls, 0 errors") and "T-1" in lines[1]


def run_cli(tmp_path, monkeypatch, capsys, **kw):
    from koi import cli
    db = tmp_path / "k.db"
    monkeypatch.setattr(cli, "_cfg", lambda a: SimpleNamespace(db_path=db))
    args = SimpleNamespace(names=kw.get("names", []), period=kw.get("period", "week"), json=kw.get("json", False))
    rc = mcp_usage_cli.cmd_usage(args)
    cap = capsys.readouterr()
    return rc, cap.out + cap.err  # an empty report is a note on stderr


def test_cli_output(tmp_path, monkeypatch, capsys):
    rc, out = run_cli(tmp_path, monkeypatch, capsys)
    assert rc == 0 and "No MCP usage recorded since" in out
    st = Store(tmp_path / "k.db")
    seed(st, "T-1", "build", 3)
    rc, out = run_cli(tmp_path, monkeypatch, capsys, names=["docs"], period="month")
    assert "docs" in out and "docs.search" in out
    rc, out = run_cli(tmp_path, monkeypatch, capsys, json=True)
    assert json.loads(out)["totals"]["calls"] == 3
    rc, out = run_cli(tmp_path, monkeypatch, capsys, names=["nope"])
    assert "No MCP usage" in out


def test_unused_uses_current_config(tmp_path):
    st = Store(tmp_path / "k.db")
    for i in range(20):
        seed(st, f"T-{i}", "build", 0, server="docs")
    assert mcp_report.unused(st, enabled={"build": set()}) == []  # all servers removed from the stage
    assert mcp_report.unused(st, enabled={}) == []  # stage gone from the workflow
    hints = mcp_report.unused(st, enabled={"build": {"docs"}})
    assert [(h["server"], h["tokens_per_run"]) for h in hints] == [("docs", 1000)]


def test_enabled_by_stage():
    from koi import mcp
    servers = mcp.load_servers({"docs": {"command": "d"}, "gh": {"command": "g", "enabled": False},
                                "spare": {"command": "s"}})
    stages = [SimpleNamespace(id="build", mcp=["docs", "gh"]), SimpleNamespace(id="review", mcp=[])]
    assert mcp_report.enabled_by_stage(servers, stages) == {"build": {"docs"}, "review": set()}
    assert mcp_report.enabled_by_stage(servers, {"b": stages[0]}) == {"build": {"docs"}}


def test_cli_hint_follows_config(tmp_path, monkeypatch, capsys):
    from koi import cli, mcp
    st = Store(tmp_path / "k.db")
    for i in range(20):
        seed(st, f"T-{i}", "build", 0, server="docs")
    rc, out = run_cli(tmp_path, monkeypatch, capsys, period="month")
    assert "HINTS" in out  # no config: newest-run fallback
    stage = SimpleNamespace(id="build", mcp=[])
    cfg = SimpleNamespace(db_path=tmp_path / "k.db", workflow=SimpleNamespace(stages=[stage]),
                          mcp=SimpleNamespace(parsed=lambda: mcp.load_servers({"docs": {"command": "d"}})))
    monkeypatch.setattr(cli, "_cfg", lambda a: cfg)
    args = SimpleNamespace(names=[], period="month", json=False)
    assert mcp_usage_cli.cmd_usage(args) == 0
    out = capsys.readouterr().out
    assert "docs" in out and "HINTS" not in out
    stage.mcp = ["docs"]
    mcp_usage_cli.cmd_usage(args)
    assert "HINTS" in capsys.readouterr().out
