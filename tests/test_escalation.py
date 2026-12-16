"""Escalation is local, decays, says its cause and does not teach modelstats (T-290)."""

from koi import modelstats, overhead
from test_engine import happy_agent, make_engine


def _e(cfg):
    e = make_engine(cfg, happy_agent)
    e._explore_roll = lambda: 1.0
    return e


def test_escalated_programmer_does_not_escalate_tester(cfg):
    e = _e(cfg)
    t = e.board.create("X", complexity="medium")
    t = e.board.update(t.id, attempts=2, last_failure="boom")
    model, why, esc = e._model_plan(t, "programmer")
    assert model == "opus" and esc and why.startswith("escalated to opus: 2 failures of sonnet")
    t = e.board.update(t.id, attempts=0)  # the stage advanced: failures are per stage
    model, why, esc = e._model_plan(t, "tester")
    assert model == "haiku" and not esc and why.startswith("default routing")


def test_reason_for_routing_and_floor(cfg):
    e = _e(cfg)
    t = e.board.create("X", complexity="medium")
    assert e._model_plan(t, "programmer")[1].startswith("default routing") and not e._model_plan(t, "programmer")[2]
    t = e.board.update(t.id, min_tiers={"programmer": "large"})
    model, why, esc = e._model_plan(t, "programmer")
    assert model == "opus" and esc and "kept floor" in why
    assert e._model_plan(t, "reviewer")[0] == "sonnet"


def test_floor_decays_one_tier_per_success(cfg):
    e = _e(cfg)
    t = e.board.create("X", complexity="small")
    t = e.board.update(t.id, min_tiers={"programmer": "large"}, role="programmer")
    e._decay_floor(t, "programmer")
    t = e.board.get(t.id)
    assert e.model_for(t, "programmer") == "sonnet"
    e._decay_floor(t, "programmer")
    t = e.board.get(t.id)
    assert e.model_for(t, "programmer") == "haiku" and not t.meta["min_tiers"]


def test_replan_resets_after_non_quality_failure(cfg):
    e = _e(cfg)
    t = e.board.create("X", complexity="small")
    e.board.update(t.id, attempts=4, role="programmer")
    e._replan(e.board.get(t.id), "programmer failed 4 times; last: out of turns 4 times")
    t = e.board.get(t.id)
    assert not t.meta["min_tiers"] and e.model_for(t, "programmer") == "haiku"


def test_learning_ignores_escalated_and_out_of_turns_runs(cfg):
    e = _e(cfg)
    for i in range(6):
        r = e.store.add_run("T-1", "tester", "opus", complexity="medium", risk="normal", escalated=True)
        e.store.set_quality(r, 1)
    assert modelstats.scores(e.store) == {}
    r = e.store.add_run("T-2", "tester", "sonnet")
    e.store.update_run(r, status="finished", outcome="max_turns_continue")
    e.store.mark_good("T-2")
    assert e.store.db.execute("SELECT quality FROM runs WHERE id=?", (r,)).fetchone()[0] is None


def test_overhead_models_section(cfg):
    e = _e(cfg)
    a = e.store.add_run("T-1", "programmer", "opus", escalated=True)
    b = e.store.add_run("T-1", "tester", "sonnet")
    e.store.update_run(a, status="finished", cost_usd=3.0)
    e.store.update_run(b, status="finished", cost_usd=1.0)
    m = overhead.report(e.store)["models"]
    assert m["opus_share"] == 0.75 and m["escalated_runs"] == 1 and m["escalated_cost"] == 3.0


def test_reviewer_bounce_floors_programmer_not_reviewer(cfg):
    e = _e(cfg)
    t = e.board.create("X", complexity="small")
    e.board.update(t.id, role="reviewer", bounces=cfg.limits.max_bounces - 1)
    e._bounce(e.board.get(t.id), "reviewer rejected the work")
    mt = e.board.get(t.id).meta["min_tiers"]
    assert "programmer" in mt and "reviewer" not in mt
