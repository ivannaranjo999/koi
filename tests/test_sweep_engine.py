"""Idle test sweeps while paused (T-168): stubbed sweep, FakeRunner."""

import datetime as dt

from koi import sweep as sweep_mod
from test_engine import make_engine
from conftest import git


def setup(cfg, monkeypatch, results, enabled=True):
    cfg.sweep.enabled = enabled
    cfg.git.verify_command = "pytest -q"
    e = make_engine(cfg, lambda role, spec: None)
    calls = []

    def fake(runner, ws, command, timeout_s, reruns=3):
        calls.append((ws, command, reruns))
        return results.pop(0) if len(results) > 1 else results[0]

    monkeypatch.setattr(sweep_mod, "sweep", fake)
    return e, calls


def bad(*ids):
    return sweep_mod.SweepResult(False, list(ids), [], "boom tail", 1.0, "pytest -q")


def flaky(*ids):
    return sweep_mod.SweepResult(True, [], list(ids), "", 1.0, "pytest -q")


def titles(e):
    return sorted(t.title for t in e.board.tickets())


def age_sweeps(e, hours=100):
    old = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=hours)).isoformat()
    e.store.db.execute("UPDATE sweeps SET ts = ?", (old,))
    e.store.db.commit()


def test_disabled_does_nothing(cfg, monkeypatch):
    e, calls = setup(cfg, monkeypatch, [bad("a::b")], enabled=False)
    e.store.set("paused", "1")
    e.tick()
    assert not calls and not e.store.recent_sweeps()


def test_not_paused_does_not_sweep(cfg, monkeypatch):
    e, calls = setup(cfg, monkeypatch, [bad("a::b")])
    e.tick()
    assert not calls


def test_paused_sweeps_and_cleans_up(cfg, monkeypatch):
    e, calls = setup(cfg, monkeypatch, [flaky()])
    e.store.set("paused", "1")
    e.tick()
    assert len(calls) == 1 and calls[0][1] == "pytest -q" and calls[0][2] == 3
    assert not calls[0][0].exists()
    assert e.store.recent_sweeps()[0]["ok"] and titles(e) == []


def test_usage_pause_sweeps(cfg, monkeypatch):
    e, calls = setup(cfg, monkeypatch, [flaky()])
    e.store.set("paused_until", (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1)).isoformat())
    e.tick()
    assert len(calls) == 1


def test_failure_one_ticket_no_duplicate(cfg, monkeypatch):
    e, calls = setup(cfg, monkeypatch, [bad("a::b")])
    e.store.set("paused", "1")
    e.tick()
    ts = e.board.tickets()
    assert [t.title for t in ts] == [f"Fix failing tests on {cfg.git.work_branch}"]
    assert ts[0].meta["kind"] == "bug" and "sweep-id: sweep:" in ts[0].body and "boom tail" in ts[0].body
    age_sweeps(e)
    e.tick()
    assert len(calls) == 2 and len(e.board.tickets()) == 1
    e.board.update(ts[0].id, status="done")
    age_sweeps(e)
    e.tick()
    assert len(e.board.tickets()) == 2


def test_flaky_created_then_updated(cfg, monkeypatch):
    e, _ = setup(cfg, monkeypatch, [flaky("a::one"), flaky("a::one", "a::two")])
    e.store.set("paused", "1")
    e.tick()
    t = e.board.tickets()[0]
    assert t.title == "Stabilize flaky tests" and t.meta["kind"] == "chore" and "a::one" in t.body
    age_sweeps(e)
    e.tick()
    ts = e.board.tickets()
    assert len(ts) == 1 and "a::two" in ts[0].body and ts[0].body.count("a::one") == 1


def test_same_sha_not_rerun_within_interval(cfg, monkeypatch):
    e, calls = setup(cfg, monkeypatch, [flaky()])
    e.store.set("paused", "1")
    e.tick()
    e.tick()
    assert len(calls) == 1
    age_sweeps(e)
    e.tick()
    assert len(calls) == 2


def test_two_branches_swept_once_each(cfg, monkeypatch):
    git("branch", "dev", cwd=cfg.repo)
    cfg.git.work_branch = "dev"
    e, calls = setup(cfg, monkeypatch, [flaky()])
    e.store.set("paused", "1")
    e.tick()
    assert {s["branch"] for s in e.store.recent_sweeps()} == {"dev", cfg.git.release_branch}


def test_no_command_skips_with_one_event(cfg, monkeypatch):
    e, calls = setup(cfg, monkeypatch, [flaky()])
    cfg.git.verify_command = None
    from koi import detect
    monkeypatch.setattr(detect, "detect_verify", lambda repo: None)
    e.store.set("paused", "1")
    e.tick()
    e.tick()
    assert not calls
    assert sum(r["kind"] == "sweep_skipped" for r in e.store.events(50)) == 1


def test_config_default_off_and_loads_without_section():
    from koi.config import Config
    c = Config(name="x", repo=".", dir=".")
    assert c.sweep.enabled is False and c.sweep.reruns == 3 and c.sweep.interval_h == 12


def test_sweep_exception_backs_off_for_interval(cfg, monkeypatch):
    e, calls = setup(cfg, monkeypatch, [flaky()])
    n = []

    def boom(*a, **k):
        n.append(1)
        raise RuntimeError("runner unavailable")

    monkeypatch.setattr(sweep_mod, "sweep", boom)
    e.store.set("paused", "1")
    for _ in range(3):
        e.tick()
    branches = len(dict.fromkeys([cfg.git.work_branch, cfg.git.release_branch]))
    assert 1 <= len(n) <= branches  # one attempt per branch, not one per tick
    assert sum(r["kind"] == "sweep_error" for r in e.store.events(50)) == len(n)


def test_partial_overlap_files_only_new_failures(cfg, monkeypatch):
    e, calls = setup(cfg, monkeypatch, [bad("a::one"), bad("a::one", "a::two")])
    e.store.set("paused", "1")
    e.tick()
    age_sweeps(e)
    e.tick()
    ts = sorted(e.board.tickets(), key=lambda t: t.id)
    assert len(calls) == 2 and len(ts) == 2
    assert "a::one" in ts[0].body and "a::two" not in ts[0].body
    assert "a::two" in ts[1].body and "a::one" not in ts[1].body
    fp_one = sweep_mod.fingerprint(cfg.git.work_branch, "a::one")
    assert f"sweep-id: {fp_one}" not in ts[1].body


def test_new_sha_swept_within_interval(cfg, monkeypatch):
    e, calls = setup(cfg, monkeypatch, [flaky()])
    e.store.set("paused", "1")
    e.tick()
    (cfg.repo / "new.txt").write_text("x\n")
    git("add", "new.txt", cwd=cfg.repo)
    git("commit", "-m", "new", cwd=cfg.repo)
    e.tick()
    assert len(calls) == 2
    e.tick()
    assert len(calls) == 2
