"""The model reason names what escalated a run, and one bounce never moves a run up (T-205)."""

import json

import pytest

from koi import fixed_values
from koi import cli, config as config_mod, escalation, projects
from koi.store import Store
from koi.workflow import parse_workflow
from test_engine import happy_agent, make_engine
from test_modelstats import seed


@pytest.fixture
def e(cfg, cost_bias):
    eng = make_engine(cfg, happy_agent)
    eng._explore_roll = lambda: 1.0
    return eng


def _run(e, t, role, tool="claude"):
    """Record a run the way run_start does; returns (id, model, reason, escalated)."""
    t = e.board.get(t.id)
    model, why, esc = e._model_plan(t, role, tool)
    rid = e.store.add_run(t.id, role, model, complexity=e._complexity(t), risk=str(t.meta.get("risk") or "normal"),
                          model_reason=why, escalated=esc, tool=tool)
    e.store.update_run(rid, status="finished", outcome="success", cost_usd=1.0)
    return rid, model, why, esc


def _review(e, t, verdict="changes_requested", **kw):
    rid = _run(e, t, "reviewer")[0]
    e._after_reviewer(e.board.get(t.id), {"verdict": verdict, **kw}, None)
    return rid


def _learned(e, complexity="medium", role="uiux", **kw):
    """A medium uiux ticket whose first run is on the learned haiku (default: sonnet)."""
    seed(e, cx=complexity, role=role)
    t = e.board.create("X", complexity=complexity, role="uiux", **kw)
    first = _run(e, t, role)
    assert first[1] == "haiku" and first[2].startswith("learned:")
    return t, first[0]


def test_two_rejections_name_the_reviewer_run(e):
    t = e.board.create("X", complexity="medium", role="uiux")
    _run(e, t, "uiux")
    _review(e, t)
    assert _run(e, t, "uiux")[1:] == ("sonnet", "default routing: uiux medium/normal → sonnet", False)
    rid = _review(e, t)
    assert _run(e, t, "uiux")[1:] == (
        "opus", f"escalated: sonnet → opus after 2 rejections (last: reviewer sonnet, run {rid})", True)


def test_one_rejection_with_escalate_after_1(e, monkeypatch):
    monkeypatch.setattr(fixed_values, "ESCALATE_AFTER", 1)
    t = e.board.create("X", complexity="medium", role="uiux")
    _run(e, t, "uiux")
    rid = _review(e, t)
    assert _run(e, t, "uiux")[2] == f"escalated: sonnet → opus after 1 rejection (reviewer sonnet, run {rid})"


def test_a_rejecting_role_of_ones_own_is_named(e, monkeypatch):
    monkeypatch.setattr(fixed_values, "ESCALATE_AFTER", 1)
    e.cfg.workflow = parse_workflow([
        {"id": "in_progress", "roles": ["uiux"]}, {"id": "testing", "roles": ["tester"], "on_fail": "in_progress"},
        {"id": "ready_to_merge", "kind": "human"}, {"id": "done", "kind": "automatic"}])
    t = e.board.create("X", complexity="medium", role="uiux", status="testing")
    rid, model = _run(e, t, "tester")[:2]
    e._reject(e.board.get(t.id), "tester", "tests failed")
    assert _run(e, t, "uiux")[2].endswith(f"after 1 rejection (tests failed, tester {model}, run {rid})")


def test_failed_attempt_names_run_and_error(e):
    t = e.board.create("X", complexity="medium", role="uiux")
    rid = _run(e, t, "uiux")[0]
    e._fail(e.board.get(t.id), "uiux", "no result")
    assert _run(e, t, "uiux")[2] == (f"escalated: sonnet → opus after 1 failed attempt (no result, run {rid}); "
                                           "the last allowed attempt runs one tier up")


def test_learned_model_survives_one_bounce(e):
    t, first = _learned(e)
    rid = _review(e, t)
    _, model, why, esc = _run(e, t, "uiux")
    assert model == "haiku" and not esc
    assert why == (f"kept on haiku as in run {first} after 1 rejection (reviewer sonnet, run {rid}); "
                   "it moves up after 2 failures")
    _review(e, t)
    _, model, why, esc = _run(e, t, "uiux")
    assert model == "sonnet" and esc and why.startswith("escalated: haiku → sonnet after 2 rejections")


def test_explored_model_survives_one_bounce(e):
    t = e.board.create("X", complexity="medium", role="uiux")
    e.store.add_run(t.id, "uiux", "haiku", complexity="medium", risk="normal", model_reason="explore: haiku instead of sonnet")
    _review(e, t)
    assert _run(e, t, "uiux")[1] == "haiku"


def test_rebase_and_continuation_keep_the_model(e):
    t, first = _learned(e)
    e.store.db.execute("UPDATE runs SET quality = NULL")  # nothing learned any more
    e._conflict(e.board.get(t.id), "merge conflict")
    assert _run(e, t, "uiux")[1:3] == (
        "haiku", f"kept on haiku as in run {first}: a rebase or a continued run does not change the model")
    e.board.update(t.id, conflicts=0, continuations=1)
    assert _run(e, t, "uiux")[1] == "haiku"
    e.board.update(t.id, continuations=0)
    assert e.model_for(e.board.get(t.id), "uiux") == "sonnet"  # a fresh stage picks anew


def test_replan_starts_afresh_and_size_change_too(e):
    t, _ = _learned(e)
    _review(e, t)
    e.board.update(t.id, complexity="large")
    assert e.model_for(e.board.get(t.id), "uiux") == "sonnet"
    e.board.update(t.id, complexity="medium")
    assert e.model_for(e.board.get(t.id), "uiux") == "haiku"
    e._replan(e.board.get(t.id), "docs only")
    e.board.update(t.id, bounces=1)
    assert e.model_for(e.board.get(t.id), "uiux") == "sonnet"


def test_kept_model_yields_to_quality_bias_and_floor(e):
    from koi.config import _build_models
    e.cfg.models = _build_models({"quality_bias": "cost"})
    t, _ = _learned(e, role="builder")
    _review(e, t)
    e.board.update(t.id, min_tiers={"builder": "large"})
    model, why, esc = e._model_plan(e.board.get(t.id), "builder")
    assert model == "opus" and esc and why.startswith("escalated: haiku → opus, kept floor")
    e.board.update(t.id, min_tiers={})
    e.cfg.models = _build_models({"quality_bias": "quality"})
    model, why, esc = e._model_plan(e.board.get(t.id), "builder")
    assert model == "opus" and not esc and why.startswith("default routing")


def test_failed_attempt_decision_only_says_escalated_when_it_is(e, monkeypatch):
    monkeypatch.setattr(fixed_values, "MAX_ATTEMPTS", 5)
    t, _ = _learned(e)
    e._fail(e.board.get(t.id), "uiux", "boom")
    assert "escalated" not in next(d for d in e.store.decisions(t.id) if d["kind"] == "retry")["reason"]


def test_opus_causes_shown(repo, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    cfg = config_mod.load(projects.init_project(repo, "demo").name)
    monkeypatch.chdir(repo)
    s = Store(cfg.db_path)
    for model, why, esc, usd in (("opus", "escalated: sonnet → opus after 2 rejections", True, 3.0),
                                 ("opus", "default routing: x", False, 1.0), ("opus", "learned: opus 90%", False, 2.0),
                                 ("opus", "kept on opus as in run 1", False, 2.0), ("opus", "fixed by ticket", False, 1.0),
                                 ("opus", None, False, 1.0), ("sonnet", "default routing: x", False, 9.0)):
        s.update_run(s.add_run("T-1", "uiux", model, model_reason=why, escalated=esc), status="finished", cost_usd=usd)
    want = {"escalation": (1, 3.0), "default": (1, 1.0), "learned": (2, 4.0), "fixed": (1, 1.0), "other": (1, 1.0)}
    assert cli.main(["get", "cost", "-o", "json"]) == 0
    assert {k: (c["runs"], c["cost"]) for k, c in json.loads(capsys.readouterr().out)["opus_causes"].items()} == want
    for args in (["get", "cost"], ["get", "cost", "--overhead"], ["get", "models", "-a"]):
        assert cli.main(args) == 0
        out = capsys.readouterr().out
        assert "OPUS RUNS BY CAUSE" in out.upper()
        assert next(ln.split() for ln in out.splitlines() if ln.startswith("escalation ")) == ["escalation", "1", "$3.00", "30%"]
    assert cli.main(["get", "models", "-a", "tester"]) == 0
    assert "BY CAUSE" not in capsys.readouterr().out.upper()
    assert escalation.opus_causes([]) == {}


def test_models_shows_the_newest_escalated_run_per_role(repo, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    cfg = config_mod.load(projects.init_project(repo, "demo").name)
    monkeypatch.chdir(repo)
    s = Store(cfg.db_path)

    def run(ticket, role, why, esc=True):
        rid = s.add_run(ticket, role, "opus", model_reason=why, escalated=esc)
        s.update_run(rid, status="finished", cost_usd=1.0)
        return rid

    assert cli.main(["get", "models", "-a"]) == 0
    assert "ESCALATED RUN" not in capsys.readouterr().out
    run("T-1", "uiux", "escalated: sonnet → opus after 2 rejections (last: old one)")
    prog = run("T-2", "uiux", "escalated: sonnet → opus after 2 rejections (last: reviewer haiku, run 727)")
    tester = run("T-3", "tester", "escalated: sonnet → opus after 1 failed attempt (no result, run 9)")
    run("T-4", "uiux", "default routing: uiux medium/normal → opus")  # an escalated run of an older koi
    run("T-5", "uiux", "learned: opus 90%", esc=False)
    assert cli.main(["get", "models", "-o", "json"]) == 0
    assert [(r["role"], r["ticket"], r["run"]) for r in json.loads(capsys.readouterr().out)["escalated"]] == [
        ("tester", "T-3", tester), ("uiux", "T-2", prog)]
    assert cli.main(["get", "models", "-a", "uiux"]) == 0
    out = capsys.readouterr().out
    section = " ".join(out[out.index("NEWEST ESCALATED RUN PER ROLE"):out.index("OPUS RUNS BY CAUSE")].split())
    assert f"T-2 {prog} escalated: sonnet -> opus after 2 rejections (last: reviewer haiku, run 727)" in section
    assert "T-3" not in section and "old one" not in section
