from __future__ import annotations

from types import SimpleNamespace

import pytest

from koi import doctor, mcp_health, mcp_doctor
from koi.mcp_probe import ProbeResult


def _cfg(cfg, servers, kind="docker"):
    cfg.runner.kind = kind
    cfg.mcp.servers = servers
    cfg.workflow.stages[0].mcp = list(servers)
    return cfg


def _probe(monkeypatch, **by_name):
    monkeypatch.setattr(mcp_health, "probe_server", lambda cfg, n, **k: by_name[n])
    monkeypatch.setattr(mcp_health, "record", lambda *a, **k: None)


def test_no_servers_no_checks(cfg, monkeypatch):
    monkeypatch.setattr(doctor, "_run", lambda *a, **k: pytest.fail("no subprocess"))
    assert doctor.check_mcp(cfg) == [] and doctor.check_mcp is mcp_doctor.check_mcp


def test_ok_slow_down_with_fix(cfg, monkeypatch):
    _cfg(cfg, {"a": {"command": "npx"}, "b": {"command": "npx"}, "c": {"command": "npx"}}, kind="local")
    _probe(monkeypatch,
           a=ProbeResult("a", "ok", latency_ms=10, tools=["t"]),
           b=ProbeResult("b", "slow", latency_ms=9000),
           c=ProbeResult("c", "down", "missing_env", "TOK is not set"))
    c = {x.name: x for x in doctor.check_mcp(cfg)}
    assert c["mcp a"].ok and "10 ms" in c["mcp a"].detail
    assert c["mcp b"].ok and "slow" in c["mcp b"].detail
    assert not c["mcp c"].ok and not c["mcp c"].required and "secrets.env" in c["mcp c"].fix


def test_docker_missing_skips_probe(cfg, monkeypatch):
    _cfg(cfg, {"fs": {"command": "uvx"}, "web": {"transport": "http", "url": "https://x.example/mcp"}})
    monkeypatch.setattr(doctor, "_run", lambda *a, **k: SimpleNamespace(returncode=1, stdout="", stderr=""))
    monkeypatch.setattr(mcp_health, "probe_server", lambda *a, **k: pytest.fail("no probe"))
    out = doctor.check_mcp(cfg)
    assert [x.name for x in out] == ["mcp web"] and "skipped" in out[0].detail


def test_probe_error_does_not_crash(cfg, monkeypatch):
    _cfg(cfg, {"a": {"command": "npx"}}, kind="local")
    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(mcp_health, "probe_server", boom)
    assert not doctor.check_mcp(cfg)[0].ok
