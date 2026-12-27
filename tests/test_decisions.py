"""Structured decision records (T-234): storage and the engine's writers."""

import sqlite3

from koi.store import Store

from conftest import git, settle, write_result
from test_conflicts import _replace, _scenario, resolving_agent
from test_engine import FixedBudget, happy_agent, make_engine, run_until_quiet
from test_release import _auto_setup, changelog_agent
from workflows import old_roles


def kinds(e, tid=None):
    return {d["kind"] for d in e.store.decisions(tid, limit=500)}


def test_store_roundtrip_truncates_and_never_raises(tmp_path):
    s = Store(tmp_path / "s.db")
    s.decision("start", "programmer", "x" * 500, "T-001", {"run": 1})
    s.decision("pacing", "pause", "")  # no ticket, empty reason
    s.decision("start", "x", "y", "T-001", {"bad": object()})
    got = s.decisions("T-001")
    assert len(got) == 2 and len(got[1]["reason"]) <= 200 and got[1]["data"] == {"run": 1}
    assert all(d["reason"] for d in s.decisions())
    assert len(s.decisions(limit=1)) == 1


def test_old_database_without_the_table_opens(tmp_path):
    path = tmp_path / "old.db"
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE state (key TEXT PRIMARY KEY, value TEXT)")
    db.commit()
    db.close()
    s = Store(path)
    s.decision("merge", "merged", "ok")
    assert s.decisions()[0]["choice"] == "merged"


def test_flow_records_start_model_split_and_merge(cfg):
    cfg.workflow = old_roles()
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Add feature")
    run_until_quiet(e)
    got = e.store.decisions(t.id, limit=100)
    assert {"start", "model", "split"} <= {d["kind"] for d in got}
    assert any(d["kind"] == "split" and d["choice"] == "single" and d["reason"] == "single ticket" for d in got)
    assert all(d["reason"] for d in got)


def test_split_records_children(cfg):
    def splitter(role, spec):
        if role == "builder":
            d = spec.workdir / "out" / "tickets"
            (d / "01-a.md").write_text("---\ntitle: A\nrole: programmer\n---\n## Plan\nx\n")
            write_result(spec, {"status": "success", "summary": "split"})

    e = make_engine(cfg, splitter)
    t = e.board.create("Big")
    e.tick()
    e.tick()
    d = [x for x in e.store.decisions(t.id) if x["kind"] == "split"][0]
    assert d["choice"] == "split" and d["data"]["children"]


def test_failure_retry_and_needs_human(cfg):
    def failing(role, spec):
        if role == "builder":
            write_result(spec, {"status": "failed", "summary": "nope"})

    cfg.limits.max_attempts = 2
    e = make_engine(cfg, failing)
    t = e.board.create("Doomed")
    run_until_quiet(e, 12)
    got = kinds(e, t.id)
    assert "retry" in got and "needs_human" in got


def test_pacing_pause_is_recorded(cfg):
    import datetime as dt
    from koi.budget import Gate

    class Closed(FixedBudget):
        def gate(self, fresh=False):
            return Gate(0, "five-hour window used up", dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1))

    e = make_engine(cfg, happy_agent, budget=Closed())
    e.board.create("Wait for tokens")
    e.tick()
    d = [x for x in e.store.decisions() if x["kind"] == "pacing"]
    assert d and "five-hour" in d[0]["reason"]


def test_same_file_wait_is_recorded_once(cfg):
    cfg.limits.max_same_file = 1
    cfg.limits.plan_ahead = 5
    e = make_engine(cfg, lambda r, s: None)
    e.board.create("Holder", status="in_progress", role="programmer", branch="koi/T-001-h", touches=["a.py"])
    w = e.board.create("Waiter", status="planned", role="programmer", touches=["a.py"])
    e.candidates()
    e.candidates()
    got = [d for d in e.store.decisions(w.id) if d["kind"] == "start"]
    assert len(got) == 1 and got[0]["choice"] == "wait" and "max_same_file=1" in got[0]["reason"]


def test_release_decision_and_release_are_recorded(cfg, tmp_path):
    _auto_setup(cfg, tmp_path)
    e = make_engine(cfg, changelog_agent)
    e.release_model_fn = lambda prompt, model: "YES: a complete fix"
    e.board.create("Ship it")
    run_until_quiet(e)
    d = [x for x in e.store.decisions() if x["kind"] == "release"]
    assert {"released"} <= {x["choice"] for x in d} and all(x["reason"] for x in d)
    assert any(x["kind"] == "merge" and x["choice"] == "merged" for x in e.store.decisions())


def test_resolver_start_and_merge_are_recorded(cfg, tmp_path):
    cfg.git.verify_command = "make test"
    e, t, _ = _scenario(cfg, tmp_path, resolving_agent(), {"app.py": _replace(1, "base\n")},
                        {"app.py": _replace(1, "feature\n")})
    assert e.merge(t) is False
    settle(e)
    e.check_runs()
    settle(e)
    settle(e)
    got = e.store.decisions(t.id)
    assert any(d["kind"] == "resolver" and d["choice"] == "start" and d["reason"] for d in got)
    assert any(d["kind"] == "merge" and d["data"].get("conflict") == "resolver" for d in got)
