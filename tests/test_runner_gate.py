"""T-321: a broken Docker pauses run starts machine-wide, alerts once, probes with backoff and resumes."""
import datetime as dt

import pytest

from koi import autoideas, runner_health
from koi.engine import Engine
from koi.store import Store
from test_engine import FixedBudget, happy_agent
from conftest import FakeRunner

KINDS = ("daemon_down", "network", "image_missing", "no_space", "permission", "cgroup")


class Broken(FakeRunner):
    def __init__(self, exc):
        super().__init__(happy_agent)
        self.exc = exc

    def start(self, spec):
        raise self.exc


def make(cfg, runner, kind="docker"):
    cfg.runner.kind = kind
    store = Store(cfg.db_path)
    return Engine(cfg, runner=runner, budget=FixedBudget(), store=store,
                  notifier=lambda *a, **k: store.event(k.get("kind", "notice"), a[0], a[1] if len(a) > 1 else None))


def problem(kind):
    return runner_health.InfraProblem(kind, f"{kind} reason", "do the fix")


def notices(e, kind):
    return [r for r in e.store.events(200) if r["kind"] == kind] if hasattr(e.store, "events") else []


def count(e, kind):
    return e.store.con.execute("SELECT COUNT(*) FROM events WHERE kind = ?", (kind,)).fetchone()[0] \
        if hasattr(e.store, "con") else len(notices(e, kind))


@pytest.mark.parametrize("kind", KINDS)
def test_infra_error_pauses_without_failing_tickets(cfg, kind):
    e = make(cfg, Broken(runner_health.InfraError(problem(kind))))
    a, b = e.board.create("A"), e.board.create("B")
    e.tick()
    e.tick()
    for t in (a, b):
        got = e.board.get(t.id)
        assert got.status == t.status and int(got.meta.get("attempts", 0)) == 0
    assert runner_health.load_gate()["closed"] and runner_health.load_gate()["reason"] == f"{kind} reason"
    assert count(e, "infra") == 1
    runs = e.store.runs(a.id)
    assert runs and all(r["outcome"] == "infra" for r in runs)
    assert e.candidates() == []
    state, detail = e.project_state()
    assert state == "paused" and f"{kind} reason" in detail and "do the fix" in detail
    assert autoideas.cached_alerts(e.store)[0]["key"] == "health:runner"


def test_runtime_error_still_fails_ticket(cfg):
    e = make(cfg, Broken(RuntimeError("boom")))
    t = e.board.create("A")
    e.tick()
    assert not runner_health.load_gate().get("closed")
    assert any(r["outcome"] == "start_failed" for r in e.store.runs(t.id))
    assert count(e, "error") >= 1


def test_second_engine_and_commands_held(cfg, tmp_path):
    runner_health.close_gate(problem("daemon_down"), dt.datetime.now(dt.timezone.utc))
    e = make(cfg, FakeRunner(happy_agent))
    e.board.create("A")
    assert e.candidates() == []
    e.schedule()
    assert e.runner.started == []


def test_probe_backoff_and_resume(cfg, monkeypatch):
    e = make(cfg, FakeRunner(happy_agent))
    t0 = dt.datetime.now(dt.timezone.utc)
    runner_health.close_gate(problem("daemon_down"), t0)
    calls, cleaned = [], []
    result = [(False, "still down")]
    monkeypatch.setattr(runner_health, "probe", lambda image, timeout=60: calls.append(1) or result[0])
    monkeypatch.setattr(runner_health, "cleanup_failed", lambda run=None: cleaned.append(1) or ["x"])
    e.runner_gate_tick()  # not due yet (first probe after 1 minute)
    assert calls == []
    g = runner_health.load_gate()
    g["next_probe"] = (t0 - dt.timedelta(seconds=1)).isoformat()
    runner_health._save(g)
    e.runner_gate_tick()
    g = runner_health.load_gate()
    assert calls == [1] and g["closed"] and g["failures"] == 1 and g["reason"] == "still down"
    assert dt.datetime.fromisoformat(g["next_probe"]) > t0
    e.runner_gate_tick()
    assert calls == [1]  # backed off
    g["next_probe"] = (t0 - dt.timedelta(seconds=1)).isoformat()
    runner_health._save(g)
    result[0] = (True, "ok")
    t = e.board.create("A")
    e.runner_gate_tick()
    assert not runner_health.load_gate()["closed"]
    assert count(e, "resume") == 1 and cleaned == [1]
    assert not any(a["key"] == "health:runner" for a in autoideas.cached_alerts(e.store))
    e.schedule()
    assert e.runner.started


def test_local_runner_ignores_gate(cfg):
    runner_health.close_gate(problem("daemon_down"), dt.datetime.now(dt.timezone.utc))
    e = make(cfg, FakeRunner(happy_agent), kind="local")
    e.board.create("A")
    assert e.candidates()
    e.runner_gate_tick()  # no probe, no error
