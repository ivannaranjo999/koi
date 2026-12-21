"""Engine MCP gate (T-369): pre-run health check, background checks, down/recovered notices."""

from koi import mcp_health, mcp_probe
from koi import workflow as w

from conftest import settle
from engine_helpers import _planned, happy_agent, make_engine
from test_mcp_runs import _stage_cfg


def _res(name="docs", status="ok", kind=None):
    from datetime import datetime, timezone
    return mcp_probe.ProbeResult(server=name, status=status, error_kind=kind, error="boom" if kind else "",
                                 checked_at=datetime.now(timezone.utc).isoformat())


def _setup(cfg, monkeypatch, results):
    _stage_cfg(cfg, ["docs"])
    calls = []

    def fake(cfg_, name, **kw):
        calls.append(name)
        return results.pop(0) if len(results) > 1 else results[0]
    monkeypatch.setattr(mcp_health, "probe_server", fake)
    seen = []

    def script(role, spec):
        seen.append(role)
        happy_agent(role, spec)
    e = make_engine(cfg, script)
    e.seen, e.calls = seen, calls
    return e


def _ticks(e, n):
    for _ in range(n):
        e.tick()
        settle(e)


def test_never_checked_probes_then_starts(cfg, monkeypatch):
    e = _setup(cfg, monkeypatch, [_res()])
    _planned(e)
    e.tick()
    assert e.seen == [] and e.calls and set(e.calls) == {"docs"}
    _ticks(e, 6)
    assert "programmer" in e.seen


def test_down_wait_no_attempt_then_recovers(cfg, monkeypatch):
    e = _setup(cfg, monkeypatch, [_res(status="down", kind="unreachable")])
    t = _planned(e)
    _ticks(e, 5)
    assert e.seen == []
    assert e.board.get(t.id).meta.get("attempts", 0) == 0
    mcp_health.record(e.store, _res())
    _ticks(e, 6)
    assert "programmer" in e.seen


def test_down_fail_needs_human(cfg, monkeypatch):
    cfg.mcp.health_on_down = "fail"
    e = _setup(cfg, monkeypatch, [_res(status="down", kind="auth")])
    t = _planned(e)
    _ticks(e, 5)
    assert e.board.get(t.id).status == "needs_human"
    assert "docs is down" in e.board.get(t.id).body and "check the token" in e.board.get(t.id).body


def test_notices_once_also_from_cli(cfg, monkeypatch):
    e = _setup(cfg, monkeypatch, [_res()])
    cfg.mcp.health_interval_min = 0
    mcp_health.record(e.store, _res())
    mcp_health.record(e.store, _res(status="down", kind="timeout"))  # as `koi mcp test` would
    _ticks(e, 4)
    mcp_health.record(e.store, _res())
    _ticks(e, 4)
    msgs = [m for m in (x["message"] for x in e.store.events_of_kind("notice")) if "MCP server" in m and "docs" in m]
    assert sum("is down" in m for m in msgs) == 1 and sum("works again" in m for m in msgs) == 1


def test_interval_probes_only_stale_and_zero_disables(cfg, monkeypatch):
    e = _setup(cfg, monkeypatch, [_res()])
    cfg.mcp.health_interval_min = 0
    _ticks(e, 2)
    assert e.calls == []
    cfg.mcp.health_interval_min = 30
    _ticks(e, 2)
    assert e.calls == ["docs"]
    _ticks(e, 3)
    assert e.calls == ["docs"]  # fresh now


def test_dashboard_request_consumed(cfg, monkeypatch):
    e = _setup(cfg, monkeypatch, [_res()])
    cfg.mcp.health_interval_min = 0
    mcp_health.request_test(e.store, "docs")
    _ticks(e, 2)
    assert e.calls == ["docs"] and mcp_health.take_requests(e.store) == []


def test_stage_without_mcp_unaffected(cfg, monkeypatch):
    e = make_engine(cfg, happy_agent)
    t = e.board.create("x")
    assert e.mcp_ready(t, "planner")
