"""Routines registry (T-261): overview rows, chips, report hooks in the engine, run, history."""

import datetime as dt
import json

import pytest

from koi import fixed_values, jobs, routines
from koi import sweep as sweep_mod
from test_engine import make_engine

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
NAMES = ["brain_upkeep", "daily_digest", "weekly_overhead", "auto_release", "branch_refresh", "test_sweep",
         "fallback_tool", "image_rebuild_after_release", "architecture_review"]


def eng(cfg):
    return make_engine(cfg, lambda role, spec: None)


def row(e, name, now=NOW):
    routines.watch(e, now)  # as the running koi does at every tick
    return next(r for r in routines.overview(e, now) if r["name"] == name)


def test_every_routine_listed_with_reasons(cfg):
    e = eng(cfg)
    cfg.sweep.enabled = False
    cfg.fallback_tool = ""
    rows = {r["name"]: r for r in routines.overview(e, NOW)}
    for n in NAMES + ["selfcheck", "image_rebuild"]:
        assert n in rows
    assert rows["selfcheck"]["kind"] == "job" and rows["brain_upkeep"]["kind"] == "routine"
    assert rows["test_sweep"]["enabled"] is False
    assert rows["test_sweep"]["reason"] == "off: sweep.enabled is false"
    assert rows["test_sweep"]["setting"] == "sweep.enabled" and rows["test_sweep"]["chip"] == "off"
    assert rows["fallback_tool"]["reason"] == "not configured: no fallback_tool"
    cfg.brain.enabled = False
    assert row(e, "weekly_overhead")["reason"] == "off: brain.enabled is false"


def test_report_and_state(cfg):
    e = eng(cfg)
    routines.report(e, "daily_digest", True, "digest sent", 1.5, now=NOW)
    r = row(e, "daily_digest")
    assert r["last_run"].startswith("2026-12-15T12:00") and r["last_ok"] is True and r["duration_s"] == 1.5
    assert r["next_run"] is None  # conditional: no fixed interval
    routines.report(e, "daily_digest", False, "boom", now=NOW)
    r = row(e, "daily_digest")
    assert r["last_ok"] is False and r["last_error"] == "boom" and r["last_result"] == "digest sent"
    assert r["chip"] == "failing"


def test_report_never_raises(cfg):
    class Boom:
        class store:
            @staticmethod
            def set(*a):
                raise RuntimeError("x")

            get = set
    routines.report(Boom, "daily_digest", True, "x")


def test_chips(cfg):
    e = eng(cfg)
    t0 = NOW
    assert row(e, "weekly_overhead", t0)["chip"] == "ok"  # watching just started
    assert row(e, "weekly_overhead", t0 + dt.timedelta(hours=169))["chip"] == "never ran"
    routines.report(e, "weekly_overhead", True, "ok", now=t0 + dt.timedelta(hours=169))
    later = t0 + dt.timedelta(hours=169 + 168 + 84)  # due 168 h after last run; grace 84 h + 1 h
    assert row(e, "weekly_overhead", later)["chip"] == "ok"
    assert row(e, "weekly_overhead", later + dt.timedelta(hours=2))["chip"] == "overdue"
    # the digest is skipped on quiet days, so it has no interval: never "never ran"/"overdue"
    assert row(e, "daily_digest", t0 + dt.timedelta(days=30))["chip"] == "ok"
    # event-driven routines are never overdue or "never ran"
    assert row(e, "auto_release", t0 + dt.timedelta(days=30))["chip"] == "ok"
    # jobs: selfcheck every 24 h
    assert row(e, "selfcheck", t0 + dt.timedelta(hours=30))["chip"] == "never ran"
    jobs.run_now(e, "selfcheck", now=t0 + dt.timedelta(hours=30))
    assert row(e, "selfcheck", t0 + dt.timedelta(hours=31))["chip"] == "ok"
    assert row(e, "selfcheck", t0 + dt.timedelta(hours=30 + 24 + 14))["chip"] == "overdue"


def test_a_new_job_is_not_reported_right_after_the_update(cfg):
    """T-536: koi watched the project for weeks when an update brought `home_cleanup`; it was "never ran" at once."""
    e = eng(cfg)
    cfg.jobs.disabled = []
    e.store.set("routines_since", (NOW - dt.timedelta(days=30)).isoformat())  # the one stamp of older versions
    routines.watch(e, NOW - dt.timedelta(days=30))
    stamps = json.loads(e.store.get(routines.SINCE_KEY))
    del stamps["home_cleanup"]  # the version before the update did not have it
    e.store.set(routines.SINCE_KEY, json.dumps(stamps | {"job_of_a_newer_koi": stamps["selfcheck"]}))
    assert row(e, "home_cleanup")["chip"] == "ok" and row(e, "selfcheck")["chip"] == "never ran"
    assert row(e, "home_cleanup", NOW + dt.timedelta(hours=23))["chip"] == "ok"
    assert row(e, "home_cleanup", NOW + dt.timedelta(hours=25))["chip"] == "never ran"
    assert "job_of_a_newer_koi" in json.loads(e.store.get(routines.SINCE_KEY))


def test_the_clock_starts_when_a_routine_is_turned_on(cfg):
    e = eng(cfg)
    cfg.jobs.disabled, cfg.brain.enabled = ["backup"], False
    assert row(e, "backup")["chip"] == row(e, "weekly_overhead")["chip"] == "off"
    cfg.jobs.disabled, cfg.brain.enabled = [], True
    later = NOW + dt.timedelta(days=30)
    assert row(e, "backup", later)["chip"] == row(e, "weekly_overhead", later)["chip"] == "ok"
    assert row(e, "backup", later + dt.timedelta(hours=25))["chip"] == "never ran"


@pytest.mark.parametrize("bad", ["2026-12-01T00:00:00+00:00", "[]", '{"selfcheck": 5}', '{"selfcheck": "x"}'])
def test_an_unreadable_stamp_starts_again(cfg, bad):
    e = eng(cfg)
    e.store.set(routines.SINCE_KEY, bad)
    assert row(e, "selfcheck")["chip"] == "ok"
    assert row(e, "selfcheck", NOW + dt.timedelta(hours=25))["chip"] == "never ran"


def test_reading_the_overview_writes_nothing(cfg):
    e = eng(cfg)
    rows = routines.overview(e, NOW)
    assert e.store.get(routines.SINCE_KEY) is None and not [r for r in rows if r["chip"] == "never ran"]


def test_sweep_next_run(cfg, monkeypatch):
    e = eng(cfg)
    cfg.sweep.enabled = True
    monkeypatch.setattr(fixed_values, "SWEEP_INTERVAL_H", 6)
    assert row(e, "test_sweep")["next_run"] is None  # never ran
    routines.report(e, "test_sweep", True, "swept", now=NOW)
    r = row(e, "test_sweep")
    assert r["next_run"] == (NOW + dt.timedelta(hours=6)).isoformat(timespec="seconds")
    # runs only while paused: a busy koi must not show it overdue or never ran
    assert row(e, "test_sweep", NOW + dt.timedelta(days=10))["chip"] == "ok"


def test_off_job_setting_keys(cfg):
    e = eng(cfg)
    cfg.runner.kind = "docker"
    cfg.jobs.disabled = ["image_rebuild"]
    r = row(e, "image_rebuild")
    assert (r["enabled"], r["setting"], r["reason"]) == (False, "jobs.disabled", "off: image_rebuild is in jobs.disabled")
    assert row(e, "selfcheck")["reason"] == "on: selfcheck is not in jobs.disabled" and row(e, "selfcheck")["enabled"] is True
    r = row(e, "image_rebuild_after_release")
    assert (r["enabled"], r["setting"], r["reason"]) == (False, "jobs.disabled", "off: image_rebuild is in jobs.disabled")
    cfg.jobs.disabled = ["image_rebuild", "selfcheck"]
    for n in ("image_rebuild", "selfcheck", "image_rebuild_after_release"):
        r = row(e, n)
        assert (r["enabled"], r["setting"], r["reason"]) == (
            False, "jobs.disabled", f"off: {n.removesuffix('_after_release')} is in jobs.disabled")
    cfg.jobs.disabled = []
    r = row(e, "image_rebuild_after_release")
    assert r["enabled"] is True and r["setting"] == "jobs.disabled"
    cfg.runner.kind = "local"
    assert row(e, "image_rebuild_after_release")["setting"] == "runner.kind"


def test_history_prefix_is_literal(cfg):
    e = eng(cfg)
    e.store.event("job", "imageXrebuild: ok")
    assert routines.history(e, "image_rebuild") == []
    e.store.event("job", "image_rebuild: ok")
    assert [h["message"] for h in routines.history(e, "image_rebuild")] == ["image_rebuild: ok"]


def test_run_refuses_non_runnable(cfg):
    e = eng(cfg)
    for n in ("daily_digest", "auto_release", "test_sweep"):
        with pytest.raises(ValueError, match="not safe to run by hand"):
            routines.run(e, n)
    with pytest.raises(ValueError):
        routines.run(e, "nope")
    assert "brain upkeep" in routines.run(e, "brain_upkeep")
    assert row(e, "brain_upkeep")["last_ok"] is True
    assert "tickets load" in routines.run(e, "selfcheck")


def test_history(cfg):
    e = eng(cfg)
    jobs.run_now(e, "selfcheck")
    e.store.event("sweep", "dev@abc: ok (0 failing, 0 flaky)")
    assert routines.history(e, "selfcheck")[0]["message"].startswith("selfcheck: ok")
    assert routines.history(e, "image_rebuild") == []
    assert routines.history(e, "test_sweep")[0]["kind"] == "sweep"
    assert routines.history(e, "fallback_tool") == []
    with pytest.raises(ValueError):
        routines.history(e, "nope")


# ------------------------------------------------------------ engine hooks
def test_brain_upkeep_reports(cfg):
    e = eng(cfg)
    e.brain_housekeeping(force=True)
    assert row(e, "brain_upkeep")["last_ok"] is True


def test_weekly_overhead_reports(cfg):
    e = eng(cfg)
    assert e.weekly_overhead(NOW) in (True, False)
    assert row(e, "weekly_overhead")["last_ok"] is True


def test_digest_reports(cfg):
    e = eng(cfg)
    e.notify = lambda *a, **k: None
    e.send_digest(NOW)
    assert row(e, "daily_digest")["last_ok"] is True
    e.build_digest = lambda now=None: 1 / 0
    e.send_digest(NOW)
    assert row(e, "daily_digest")["last_ok"] is False


def test_sweep_reports(cfg, monkeypatch):
    cfg.sweep.enabled = True
    cfg.commands.verify = "pytest -q"
    e = eng(cfg)
    monkeypatch.setattr(sweep_mod, "sweep", lambda *a, **k: sweep_mod.SweepResult(True, [], [], "", 1.0, "pytest -q"))
    e.store.set("paused", "1")
    e.tick()
    import time
    end = time.time() + 10
    while e.background.running() and time.time() < end:
        time.sleep(0.01)
    e.poll_background()
    r = row(e, "test_sweep", dt.datetime.now(UTC))
    assert r["last_ok"] is True and "ok (0 failing" in r["last_result"]


def test_sweep_skip_reports(cfg, monkeypatch):
    cfg.sweep.enabled = True
    cfg.commands.verify = ""
    from koi import detect
    monkeypatch.setattr(detect, "detect_verify", lambda repo: None)
    e = eng(cfg)
    e.store.set("paused", "1")
    e._idle_work()
    assert "no test command" in row(e, "test_sweep", dt.datetime.now(UTC))["last_result"]


def test_branch_refresh_reports(cfg):
    e = eng(cfg)
    e.sync_remote(force=True)  # the first one after a start refreshes them
    assert row(e, "branch_refresh", dt.datetime.now(UTC))["last_ok"] is True


def test_release_reports(cfg):
    e = eng(cfg)
    e.auto_release()
    r = row(e, "auto_release", dt.datetime.now(UTC))
    assert r["last_ok"] is True and r["last_result"]


def test_fallback_reports(cfg, monkeypatch):
    e = eng(cfg)
    monkeypatch.setattr(e, "fallback_tool", lambda t, role: "codex")
    monkeypatch.setattr(e, "try_start", lambda *a, **k: True)
    monkeypatch.setattr(e, "is_command_role", lambda role: False)

    class T:
        id = "T-1"
    assert e.start_fallbacks([(T(), "programmer")], 1) == 1
    assert "T-1 programmer started on codex" in row(e, "fallback_tool", dt.datetime.now(UTC))["last_result"]


def test_image_hold_reports(cfg, monkeypatch):
    cfg.runner.kind = "docker"
    e = eng(cfg)
    monkeypatch.setattr(e, "image_rebuild_holds", lambda role, **k: True)
    t = e.board.create("x", "## Goal\nx\n")
    e.board.update(t.id, status="planned")
    e.candidates()
    assert row(e, "image_rebuild_after_release", dt.datetime.now(UTC))["last_ok"] is True


def test_release_recovers_with_unchanged_inputs(cfg, monkeypatch):
    from koi import gitcore
    e = eng(cfg)
    e.auto_release()
    real = e._decide_release
    monkeypatch.setattr(e, "_decide_release", lambda: (_ for _ in ()).throw(gitcore.GitError("boom")))
    e.auto_release()
    assert row(e, "auto_release", dt.datetime.now(UTC))["chip"] == "failing"
    monkeypatch.setattr(e, "_decide_release", lambda: (real()[0], False))
    e.auto_release()
    assert row(e, "auto_release", dt.datetime.now(UTC))["chip"] == "ok"


def test_sweep_job_error_reports_failing(cfg):
    from koi.background import Finished
    cfg.sweep.enabled = True
    e = eng(cfg)
    e._finish_sweep(Finished("sweep:main", "sweep", None, None, RuntimeError("crash")))
    r = row(e, "test_sweep", dt.datetime.now(UTC))
    assert r["chip"] == "failing" and "crash" in r["last_error"]


def test_release_failure_stays_failing_while_waiting_to_retry(cfg, monkeypatch):
    from koi.release import ReleaseError
    from koi.release_decide import Decision
    cfg.git.release = "auto"
    e = eng(cfg)
    monkeypatch.setattr(e, "_decide_release", lambda: (Decision("release", "ready"), False))

    def boom(*a, **k):
        raise ReleaseError("push refused")
    monkeypatch.setattr(e, "_start_release", boom)
    monkeypatch.setattr(e, "notify", lambda *a, **k: None)
    e.auto_release()
    assert row(e, "auto_release", dt.datetime.now(UTC))["chip"] == "failing"
    e.auto_release()  # inside the retry window: no new attempt, the chip must not turn ok
    r = row(e, "auto_release", dt.datetime.now(UTC))
    assert r["chip"] == "failing" and "push refused" in r["last_error"]
