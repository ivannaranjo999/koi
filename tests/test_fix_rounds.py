"""T-580: a fix round with only small review findings runs once on the medium tier, then the normal one."""

import pytest
from conftest import write_result
from engine_helpers import happy_agent, make_engine, run_until_quiet
from test_escalation_reason import _review, _run
from test_outage import _down, _over

from koi import drop_ops, escalation, fix_rounds, modelstats, ops
from koi.config import _build_models
from koi.executors import Usage
from koi.views import ticket as ticket_view

DOCS = {"finding_kinds": ["docs", "changelog"], "blocking_kind": "docs"}


@pytest.fixture
def e(cfg):
    cfg.models = _build_models({"quality_bias": "quality"})  # normal medium builds start on the strongest tier
    eng = make_engine(cfg, happy_agent)
    eng._explore_roll = lambda: 1.0
    return eng


def _ticket(e, review=DOCS, **kw):
    """A medium ticket whose first build ran on opus and was then rejected with `review`; (ticket, reviewer run)."""
    t = e.board.create("X", complexity="medium", **kw)
    assert _run(e, t, "builder")[1] == "opus"
    return t, _review(e, t, **review)


def _next(e, t):
    return e._model_plan(e.board.get(t.id), "builder")


# ---------------------------------------------------------------- the kinds
@pytest.mark.parametrize("result, kinds", [
    ({"finding_kinds": ["changelog", "docs", "docs"]}, ["docs", "changelog"]),
    ({"finding_kinds": ["missing_test", "house_rule"], "blocking_kind": "code"}, ["house_rule", "missing_test"]),
    ({"blocking_kind": "docs"}, ["docs"]),
    ({"blocking_kind": "code", "house_rules": ["one-text"]}, []),
    ({}, []),
    ({"finding_kinds": ["docs", "code"], "blocking_kind": "docs"}, []),
    ({"finding_kinds": ["typo"]}, []),
    ({"finding_kinds": [], "blocking_kind": "docs"}, []),
    ({"finding_kinds": "docs", "blocking_kind": "docs"}, []),
    ({"finding_kinds": None, "blocking_kind": "docs"}, []),
    ({"finding_kinds": ["docs", ["docs"], 3]}, []),
])
def test_small_kinds(result, kinds):
    assert fix_rounds.small_kinds(result) == kinds


@pytest.mark.parametrize("kinds, words", [
    (["docs"], "docs"), (["docs", "changelog"], "docs and changelog"),
    (["docs", "house_rule", "missing_test"], "docs, house rules and missing tests")])
def test_reason(kinds, words):
    assert fix_rounds.reason({"run": 12, "kinds": kinds}, "sonnet", "opus") == (
        f"small fix: sonnet instead of opus, the review found only {words} (run 12)")


# ---------------------------------------------------------------- one cheap round
def test_only_small_findings_run_on_the_medium_tier(e):
    t, rid = _ticket(e)
    assert e.board.get(t.id).meta["fix_round"] == {"run": rid, "kinds": ["docs", "changelog"]}
    assert _next(e, t) == ("sonnet", f"small fix: sonnet instead of opus, the review found only docs and changelog (run {rid})", False)
    assert e._model_plan(e.board.get(t.id), "reviewer")[1].startswith("default routing")


def test_a_rejected_cheap_run_is_followed_by_the_strongest_tier(e):
    t, _ = _ticket(e)
    cheap = _run(e, t, "builder")
    _review(e, t, **DOCS)
    assert e.store.run(cheap[0])["quality"] == 0
    assert _next(e, t)[0] == "opus"


def test_a_failed_cheap_run_is_followed_by_the_strongest_tier(e):
    t, _ = _ticket(e)
    rid = _run(e, t, "builder")[0]
    e.store.update_run(rid, status="failed", outcome="no_result")
    e._fail(e.board.get(t.id), "builder", "no result")
    assert _next(e, t)[0] == "opus"
    _run(e, t, "builder")
    e.board.update(t.id, attempts=0)  # that run passed
    _review(e, t, **DOCS)
    assert _next(e, t)[0] == "opus"  # small again, but the cheap round is used up


@pytest.mark.parametrize("handoff", ["half done", ""])  # with and without progress
def test_an_out_of_turns_cheap_run_goes_on_with_the_strongest_tier(e, tmp_path, handoff):
    t, _ = _ticket(e)
    rid = _run(e, t, "builder")[0]
    (tmp_path / "handoff.md").write_text(handoff)
    assert e._out_of_turns(e.board.get(t.id), "builder", e.store.run(rid), Usage(), tmp_path, tmp_path / "none",
                           tmp_path / "handoff.md") is True
    assert _next(e, t)[0] == "opus"
    said = next(d for d in e.store.decisions(t.id) if d["kind"] == "continue")["reason"]
    assert "same role and model" not in said and "the next run uses opus" in said


def test_a_later_rebase_does_not_use_it(e):
    t, _ = _ticket(e)
    _run(e, t, "builder")
    e._conflict(e.board.get(t.id), "merge conflict")
    assert _next(e, t)[0] == "opus"


def test_a_new_plan_allows_a_cheap_round_again(e):
    t, _ = _ticket(e)
    cheap = _run(e, t, "builder")[0]
    e.store.update_run(cheap, started_at="2026-01-01T00:00:00+00:00")
    e._replan(e.board.get(t.id), "docs only")
    assert e.board.get(t.id).meta["fix_round"] is None
    _run(e, t, "builder")
    _review(e, t, **DOCS)
    assert _next(e, t)[1].startswith("small fix:")


# ---------------------------------------------------------------- when it does not apply
@pytest.mark.parametrize("review", [
    {"finding_kinds": ["docs", "code"]}, {"finding_kinds": ["nope"]}, {}, {"blocking_kind": "code", "house_rules": ["x"]}])
def test_other_findings_run_on_the_strongest_tier(e, review):
    t, _ = _ticket(e, review)
    assert e.board.get(t.id).meta["fix_round"] is None and _next(e, t)[0] == "opus"


def test_failed_tests_on_merged_code_clear_it(e):
    t, _ = _ticket(e)
    e._bounce(e.board.get(t.id), "`pytest` failed on the merged code")
    assert e.board.get(t.id).meta["fix_round"] is None and _next(e, t)[0] == "opus"


@pytest.mark.parametrize("meta", [
    {"risk": "sensitive"}, {"min_tiers": {"builder": "large"}}, {"min_tiers": {"builder": "small"}}, {"attempts": 1},
    {"continuations": 1}, {"fix_round": "docs"}, {"fix_round": {"run": 1}}, {"fix_round": {"run": 1, "kinds": ["code"]}}])
def test_ticket_facts_that_forbid_it(e, meta):
    t, _ = _ticket(e)
    e.board.update(t.id, **meta)  # after the review
    assert _next(e, t)[0] == "opus"


def test_retry_and_undrop_clear_it(e):
    t, _ = _ticket(e)
    ops.retry(e.board, t.id)
    assert e.board.get(t.id).meta["fix_round"] is None and _next(e, t)[0] == "opus"
    t, _ = _ticket(e)
    drop_ops.drop(e.store, e.board, t.id, "not now")
    drop_ops.undrop(e.store, e.board, t.id)
    assert e.board.get(t.id).meta["fix_round"] is None


def test_retry_undrop_and_replan_reset_the_same_fields(e):
    used = {"attempts": 1, "bounces": 2, "docs_bounces": 1, "conflicts": 1, "infra_failures": 1,
            "fix_round": {"run": 1, "kinds": ["docs"]}}
    assert set(used) == set(ops.NEW_START)

    def reset(act, **meta):
        t = e.board.create("X", **{**used, **meta})
        act(t)
        got = e.board.get(t.id).meta
        assert {k: got[k] for k in used} == ops.NEW_START
        return got

    assert reset(lambda t: ops.retry(e.board, t.id), return_to="review")["return_to"] is None
    assert reset(lambda t: drop_ops.undrop(e.store, e.board, t.id), status="dropped", return_to="review")["return_to"] is None
    reset(lambda t: e._replan(t, "too many rejections"))


def test_fixed_models_and_tools_with_one_model_stay(e):
    t, _ = _ticket(e)
    e.board.update(t.id, model="large")
    assert _next(e, t) == ("opus", "fixed by ticket", False)
    e.board.update(t.id, model="auto")
    e.cfg.roles["builder"].model = "large"
    assert _next(e, t) == ("opus", "fixed by builder config", False)
    e.cfg.roles["builder"].model = "auto"
    assert not e._model_plan(e.board.get(t.id), "builder", "codex")[1].startswith("small fix:")  # no names at all
    e.cfg.models.medium = "opus"
    assert _next(e, t)[0] == "opus" and not _next(e, t)[1].startswith("small fix:")


def test_a_normal_tier_of_medium_stays(e):
    e.cfg.models = _build_models({"quality_bias": "cost", "routing": {"builder": {"medium": "medium"}}})
    t = e.board.create("X", complexity="medium")
    _run(e, t, "builder")
    _review(e, t, **DOCS)
    assert _next(e, t)[0] == "sonnet" and not _next(e, t)[1].startswith("small fix:")


# ---------------------------------------------------------------- what koi learns from it
def test_cheap_runs_are_no_evidence_and_no_origin(e):
    t, _ = _ticket(e)
    first = e.store.last_run(t.id, "builder")["id"]
    cheap = _run(e, t, "builder")[0]
    e.store.set_quality(cheap, 1)
    assert {k[4] for k in modelstats.scores(e.store) if k[1] == "builder"} == {"opus"}
    assert escalation.origin(e.store, e.board.get(t.id), "builder", "claude", "medium", "normal")["id"] == first


# ---------------------------------------------------------------- the whole loop
def _agent(reviews, before=lambda role, spec: False):
    def script(role, spec):
        if before(role, spec):
            return
        if role == "reviewer" and reviews:
            write_result(spec, {"status": "success", "summary": "reviewed", **reviews.pop(0)})
        else:
            happy_agent(role, spec)
    return script


def test_the_loop_and_koi_describe(cfg):
    small = {"verdict": "changes_requested", **DOCS}
    cfg.models = _build_models({"quality_bias": "quality"})
    e = make_engine(cfg, _agent([dict(small), dict(small)]))
    e._explore_roll = lambda: 1.0
    t = e.board.create("X", complexity="medium")
    run_until_quiet(e)
    assert e.board.get(t.id).status == "ready_to_merge"
    builds = [r for r in reversed(e.store.runs(t.id)) if r["role"] == "builder"]
    assert [r["model"] for r in builds] == ["opus", "sonnet", "opus"]
    assert "small fix: sonnet instead of opus, the review found only docs and changelog" in " ".join(
        ticket_view.render(e.cfg, e.board, e.store, t.id).split())


def test_an_outage_keeps_the_cheap_round(cfg):
    down = []

    def before(role, spec):
        if role == "builder" and spec.model == "sonnet" and not down:
            down.append(spec.run_id)
            _down(role, spec)
            return True
        return False

    cfg.models = _build_models({"quality_bias": "quality"})
    e = make_engine(cfg, _agent([{"verdict": "changes_requested", **DOCS}], before))
    e._explore_roll = lambda: 1.0
    t = e.board.create("X", complexity="medium")
    run_until_quiet(e)
    assert down and e.store.run(down[0])["outcome"] == "outage"
    _over(e)
    run_until_quiet(e)
    builds = [r for r in reversed(e.store.runs(t.id)) if r["role"] == "builder"]
    assert [r["model"] for r in builds] == ["opus", "sonnet", "sonnet"]
    assert e.board.get(t.id).status == "ready_to_merge"
