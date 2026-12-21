"""Engine records MCP usage per run (T-372)."""

import json

from test_engine import happy_agent, make_engine, run_until_quiet
from test_mcp_runs import _healthy, _stage_cfg


def _agent(stream):
    def script(role, spec):
        happy_agent(role, spec)
        if role == "programmer" and stream is not None:
            f = spec.workdir / "out" / "stream.jsonl"
            f.write_text(stream + f.read_text())
    return script


def _stream():
    ev = [{"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "a", "name": "mcp__docs__search"}]}},
          {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "a", "content": "result text"}]}}]
    return "\n".join(json.dumps(x) for x in ev) + "\n"


def _go(cfg, stream, servers=("docs",)):
    _stage_cfg(cfg, list(servers))
    e = make_engine(cfg, _agent(stream))
    _healthy(e)
    _schema(e, "docs", 120)
    e.board.create("Add feature")
    run_until_quiet(e)
    return e


def _schema(e, name, tokens):
    """Health entry with a known tools/list cost, as a probe would record it."""
    from datetime import datetime, timezone
    from koi import mcp_health, mcp_probe
    mcp_health.record(e.store, mcp_probe.ProbeResult(server=name, status="ok", schema_tokens=tokens,
                                                    checked_at=datetime.now(timezone.utc).isoformat()))


def _prog(e):
    return [r for r in e.store.runs() if r["role"] == "programmer"][0]["id"]


def test_run_with_mcp_stores_servers_and_calls(cfg):
    e = _go(cfg, _stream())
    got = e.store.mcp_for_run(_prog(e))
    assert [s["server"] for s in got["servers"]] == ["docs"] and got["servers"][0]["stage"] == "planned"
    assert got["servers"][0]["schema_tokens"] == 120  # from the health store
    run = [r for r in e.store.runs() if r["role"] == "programmer"][0]
    assert got["servers"][0]["turns"] == run["num_turns"] == 3  # from the run's stream result
    assert got["calls"][0]["tool"] == "search" and got["calls"][0]["result_tokens"] > 0


def test_run_without_mcp_writes_nothing(cfg):
    e = make_engine(cfg, _agent(_stream()))
    e.board.create("Add feature")
    run_until_quiet(e)
    assert e.store.mcp_runs_since("2000-01-01") == []


def test_broken_transcript_does_not_fail_run(cfg, monkeypatch):
    from koi import mcp_usage
    monkeypatch.setattr(mcp_usage, "parse_calls", lambda p: 1 / 0)
    e = _go(cfg, _stream())
    assert any(ev["kind"] == "mcp_usage_error" for ev in e.store.events(50))
    assert [r["status"] for r in e.store.runs() if r["role"] == "programmer"] == ["finished"]
