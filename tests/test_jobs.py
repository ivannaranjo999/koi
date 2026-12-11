from __future__ import annotations

import datetime as dt
import time

import pytest

from koi import config as config_mod, jobs
from koi.config import JobsConfig
from tests.test_engine import make_engine

T0 = dt.datetime(2026, 1, 1, 12, 0, tzinfo=dt.timezone.utc)


@pytest.fixture
def engine(cfg):
    return make_engine(cfg, lambda role, spec: None)


@pytest.fixture(autouse=True)
def clean_registry():
    saved = dict(jobs.REGISTRY)
    jobs.REGISTRY.clear()
    yield
    jobs.REGISTRY.clear()
    jobs.REGISTRY.update(saved)


def reg(name="j", when="every", fn=None, **kw):
    calls = []

    def default(engine, deadline):
        calls.append(name)
        return "did it"

    kw.setdefault("every_hours", 1 if when == "every" else 0)
    jobs.register(jobs.Job(name, name.upper(), when, fn or default, **kw))
    return calls


def test_builtin_selfcheck_registered():
    import importlib
    importlib.reload(jobs)
    assert "selfcheck" in jobs.REGISTRY


def test_every_fires_when_due_and_computes_next_run(engine):
    calls = reg()
    assert jobs.run_due(engine, T0).startswith("j: ok: did it")
    st = jobs.load_state(engine, "j")
    assert st["last_ok"] and st["next_run"] == "2026-01-01T13:00:00+00:00" and not st["running"]
    assert jobs.run_due(engine, T0 + dt.timedelta(minutes=59)) is None
    assert jobs.run_due(engine, T0 + dt.timedelta(hours=1))
    assert calls == ["j", "j"]
    assert [e["message"] for e in engine.store.events() if e["kind"] == "job"][0].startswith("j: ok")


def test_idle_needs_no_candidates_and_no_runs(engine, monkeypatch):
    calls = reg("i", "idle")
    monkeypatch.setattr(engine, "candidates", lambda: [("t", "planner")])
    assert jobs.run_due(engine, T0) is None
    monkeypatch.setattr(engine, "candidates", lambda: [])
    assert jobs.run_due(engine, T0)
    assert jobs.run_due(engine, T0 + dt.timedelta(minutes=5)) is None  # default 1 h gap
    assert calls == ["i"]


def test_paused_runs_only_while_usage_paused(engine, monkeypatch):
    calls = reg("p", "paused")
    monkeypatch.setattr(engine, "usage_paused", lambda: False)
    assert jobs.run_due(engine, T0) is None
    monkeypatch.setattr(engine, "usage_paused", lambda: True)
    assert jobs.run_due(engine, T0)
    assert calls == ["p"]


def test_never_while_agent_run_active(engine):
    calls = reg()
    engine.store.add_run("T-1", "programmer", "sonnet")
    assert jobs.run_due(engine, T0) is None
    with pytest.raises(ValueError, match="agent run is active"):
        jobs.run_now(engine, "j", T0)
    assert calls == []


def test_one_job_at_a_time(engine):
    calls = reg("a")
    reg("b")
    assert jobs.run_due(engine, T0).startswith("a:")
    assert jobs.run_due(engine, T0).startswith("b:")  # one per call, never two
    assert jobs.run_due(engine, T0) is None
    # a running flag blocks a second start (also run_now)
    engine.store.set("job:a", '{"running": true, "started": "%s"}' % T0.isoformat())
    with pytest.raises(ValueError, match="already running"):
        jobs.run_now(engine, "b", T0)
    assert jobs.run_due(engine, T0 + dt.timedelta(days=1)) is not None  # stale flag ignored


def test_exception_is_recorded_not_raised(engine):
    def boom(e, d):
        raise RuntimeError("bad")

    reg("x", fn=boom)
    assert jobs.run_due(engine, T0) == "x: failed: RuntimeError: bad"
    assert jobs.load_state(engine, "x")["last_ok"] is False


def test_timeout(engine):
    reg("slow", fn=lambda e, d: time.sleep(1) or "late", max_minutes=0.005)
    assert "timed out" in jobs.run_due(engine, T0)
    assert jobs.load_state(engine, "slow")["last_ok"] is False


def test_disabled_and_unknown_never_run(engine):
    calls = reg()
    engine.cfg.jobs = JobsConfig(disabled=["j"])
    assert jobs.run_due(engine, T0) is None
    with pytest.raises(ValueError, match="disabled"):
        jobs.run_now(engine, "j", T0)
    with pytest.raises(ValueError, match="unknown"):
        jobs.run_now(engine, "nope", T0)
    engine.cfg.jobs = JobsConfig(enabled=False)
    assert jobs.run_due(engine, T0) is None
    assert calls == []


def test_run_now_ignores_schedule(engine):
    calls = reg()
    jobs.run_due(engine, T0)
    assert jobs.run_now(engine, "j", T0 + dt.timedelta(minutes=1)).startswith("j: ok")
    assert calls == ["j", "j"]


def test_status(engine):
    reg()
    s = jobs.status(engine, T0)[0]
    assert s["name"] == "j" and s["enabled"] and s["last_run"] is None and s["schedule"] == "every 1 h"
    jobs.run_due(engine, T0)
    s = jobs.status(engine, T0)[0]
    assert s["last_result"] == "did it" and s["next_run"].startswith("2026-01-01T13:00")


def test_engine_tick_runs_job(engine):
    calls = reg()
    engine.tick()
    assert calls == ["j"]


def test_settings_machine_default_and_project_override(tmp_path, monkeypatch, repo):
    import yaml
    from koi import paths, projects
    monkeypatch.setenv("KOI_HOME", str(tmp_path / "koi"))
    projects.init_project(repo, "demo")
    assert config_mod.load("demo").jobs.enabled is True  # old yaml without the key
    gp = paths.global_config()
    gp.parent.mkdir(parents=True, exist_ok=True)
    gp.write_text(yaml.safe_dump({"defaults": {"jobs": {"enabled": False, "disabled": ["a"]}}}))
    c = config_mod.load("demo")
    assert c.jobs.enabled is False and c.jobs.disabled == ["a"]
    pp = paths.project_config("demo")
    raw = yaml.safe_load(pp.read_text())
    raw["jobs"] = {"enabled": True}
    pp.write_text(yaml.safe_dump(raw))
    c = config_mod.load("demo")
    assert c.jobs.enabled is True and c.jobs.disabled == ["a"]
