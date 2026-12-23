"""How often the planner asks, and bounces and re-plans before and after it could (T-408)."""
import json

import pytest

from koi import cli, config, overhead, question_stats as qst
from koi.store import Store


def at(hour):
    return f"2026-12-{1 + hour // 24:02d}T{hour % 24:02d}:00:00+00:00"


@pytest.fixture
def store(cfg):
    return Store(cfg.db_path)


def plan(store, tid, hour, status="finished"):
    store.db.execute("INSERT INTO runs (ticket_id, role, status, started_at, ended_at, workdir, model) "
                     "VALUES (?, 'planner', ?, ?, ?, '', 'opus')", (tid, status, at(hour), at(hour)))


def decide(store, kind, choice, tid, hour):
    store.decision(kind, choice, "why", tid)
    store.db.execute("UPDATE decisions SET ts = ? WHERE id = (SELECT max(id) FROM decisions)", (at(hour),))


def test_empty(store):
    rep = qst.report(store)
    assert (rep["plans"], rep["asked_share"], rep["since"]) == (0, None, None)
    assert qst.line(rep) == "Planner questions: no plans yet"


def test_share_and_before_after(store):
    plan(store, "T-1", 1)
    plan(store, "T-2", 2)
    for choice in ("bounce 1", "bounce 2", "replan", "infra", "attempt 2"):
        decide(store, "retry", choice, "T-1", 3)
    plan(store, "T-1", 4)  # planned again, still before
    for tid, choice, hour in (("T-3", "none", 10), ("T-4", "go", 11), ("T-5", "wait", 12), ("T-1", "none", 13)):
        plan(store, tid, hour)
        decide(store, "questions", choice, tid, hour)
    plan(store, "T-6", 14, status="failed")  # no plan
    decide(store, "retry", "bounce 1", "T-4", 15)
    rep = qst.report(store)
    assert (rep["plans"], rep["asked"], rep["waited"], rep["asked_share"], rep["waited_share"]) == (4, 2, 1, 0.5, 0.25)
    assert rep["since"] == at(10)
    assert rep["before"] == {"tickets": 2, "bounces": 1.0, "replans": 0.5}
    assert rep["after"] == {"tickets": 3, "bounces": 0.33, "replans": 0.0}
    assert qst.line(rep) == ("Planner questions: asked on 2 of 4 plans (1 waited); re-plans per ticket 0.5 -> 0.0, "
                             "bounces 1.0 -> 0.3")


def test_period_limits_the_share_only(store):
    decide(store, "questions", "go", "T-1", 1)
    rep = qst.report(store, at(5))
    assert rep["plans"] == 0 and rep["after"]["tickets"] == 1
    assert qst.line(rep) == ("Planner questions: no plans in this period; re-plans per ticket n/a -> 0.0, "
                             "bounces n/a -> 0.0")


def test_shown_in_cost_overhead(store, repo, capsys):
    assert cli.main(["init", str(repo), "--name", "p", "--runner", "local", "--yes"]) == 0
    capsys.readouterr()
    assert cli.main(["-p", "p", "cost", "--overhead"]) == 0
    assert "Planner questions: no plans yet" in capsys.readouterr().out
    s = Store(config.load("p").db_path)
    s.decision("questions", "go", "Colour?", "T-1")
    assert cli.main(["-p", "p", "cost", "--overhead", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["questions"]["asked"] == 1
    assert "asked on 1 of 1 plans (0 waited)" in overhead.report_text(overhead.report(s))
