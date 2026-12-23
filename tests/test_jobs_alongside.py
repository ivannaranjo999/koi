"""Jobs on a worker thread (`alongside`), jobs that use tokens and jobs that ask for a later try (T-434)."""
from __future__ import annotations

import datetime as dt
import threading

import pytest

from koi import jobs
from tests.test_engine import make_engine
from tests.test_jobs import T0, clean_registry, reg  # noqa: F401 - the fixture empties the registry


@pytest.fixture
def engine(cfg):
    return make_engine(cfg, lambda role, spec: None)


def wait(engine):
    for _, _, th, _ in jobs._workers(engine).values():
        th.join(5)


def test_runs_beside_agents_without_holding_the_loop(engine, monkeypatch):
    go, told = threading.Event(), []
    reg("w", fn=lambda e, d: go.wait(5) and "done", alongside=True)
    plain = reg("plain")
    monkeypatch.setattr(engine.store, "active_runs", lambda: [{"id": 1}])
    monkeypatch.setattr(engine, "notify", lambda *a, **k: told.append(a))
    assert jobs.run_due(engine, T0) is None
    assert jobs.load_state(engine, "w")["running"] and jobs.run_due(engine, T0) is None  # started once
    go.set()
    wait(engine)
    assert jobs.run_due(engine, T0) == "w: ok: done"
    assert not jobs.load_state(engine, "w")["running"] and plain == [] and told == []


def test_failure_tells_the_person(engine, monkeypatch):
    told = []
    monkeypatch.setattr(engine, "notify", lambda text, **k: told.append((text, k["kind"])))
    reg("w", fn=lambda e, d: 1 / 0, alongside=True)
    jobs.run_due(engine, T0)
    wait(engine)
    assert jobs.run_due(engine, T0).startswith("w: failed: ZeroDivisionError")
    assert told[0][1] == "human_action" and "w: failed" in told[0][0]


def test_worker_out_of_time_is_recorded(engine, monkeypatch):
    go = threading.Event()
    monkeypatch.setattr(engine, "notify", lambda *a, **k: None)
    reg("w", fn=lambda e, d: go.wait(5), alongside=True, max_minutes=1)
    jobs.run_due(engine, T0)
    assert "timed out after 1 min" in jobs.run_due(engine, T0 + dt.timedelta(minutes=2))
    go.set()


def test_token_job_waits_while_paused(engine, monkeypatch):
    calls = reg("t", tokens=True)
    monkeypatch.setattr(engine, "is_paused", lambda: True)
    assert jobs.run_due(engine, T0) is None and calls == []
    assert jobs.run_now(engine, "t", T0).startswith("t: ok")  # by hand: the person decided


def test_later_is_retried_sooner_than_the_schedule(engine):
    def fn(e, d):
        raise jobs.Later("no network", 24)
    reg("l", every_hours=168, fn=fn)
    assert jobs.run_due(engine, T0) == "l: ok: postponed: no network"
    assert jobs.load_state(engine, "l")["next_run"] == "2026-01-02T12:00:00+00:00"
    assert jobs.run_due(engine, T0 + dt.timedelta(hours=23)) is None
    assert jobs.run_due(engine, T0 + dt.timedelta(hours=24))
    assert jobs.status(engine, T0)[0]["next_run"].startswith("2026-01-03")


def _listed(engine):
    return [(r["role"], r["name"], r["ai"]) for r in engine.activities()]


def test_worker_job_is_listed_while_its_thread_runs(engine):
    go = threading.Event()
    reg("w", fn=lambda e, d: go.wait(5) and "done", alongside=True)
    jobs.run_due(engine, T0, showing=engine.showing)
    with engine.showing("merge", ["T-001"]):  # a step of the loop beside it
        assert _listed(engine) == [("job", "w", False), ("merge", "step:merge:T-001", False)]
    assert _listed(engine) == [("job", "w", False)]
    go.set()
    wait(engine)
    assert _listed(engine) == []  # ended: not listed, even before the next tick stores its outcome
    assert jobs.run_due(engine, T0) == "w: ok: done"


def test_stopping_koi_unlists_a_worker_job(engine, request):
    go = threading.Event()
    request.addfinalizer(go.set)
    reg("w", fn=lambda e, d: go.wait(5), alongside=True)
    jobs.run_due(engine, T0)
    assert _listed(engine)
    engine.stop_background()
    assert _listed(engine) == []
