"""Escalation is local, decays, says its cause and does not teach modelstats (T-290)."""

from koi import modelstats, ops, overhead
from test_engine import happy_agent, make_engine


def _e(cfg):
    e = make_engine(cfg, happy_agent)
    e._explore_roll = lambda: 1.0
    return e


def test_escalated_programmer_does_not_escalate_reviewer(cfg, cost_bias):
    e = _e(cfg)
    t = e.board.create("X", complexity="medium")
    t = e.board.update(t.id, attempts=2, last_failure="boom")
    model, why, esc = e._model_plan(t, "programmer")
    assert model == "opus" and esc and why.startswith("escalated: sonnet → opus after 2 failed attempts (last: boom)")
    t = e.board.update(t.id, attempts=0)  # the stage advanced: failures are per stage
    model, why, esc = e._model_plan(t, "reviewer")
    assert model == "sonnet" and not esc and why.startswith("default routing")


def test_reason_for_routing_and_floor(cfg, cost_bias):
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
        r = e.store.add_run("T-1", "reviewer", "opus", complexity="medium", risk="normal", escalated=True)
        e.store.set_quality(r, 1)
    assert modelstats.scores(e.store) == {}
    r = e.store.add_run("T-2", "reviewer", "sonnet")
    e.store.update_run(r, status="finished", outcome="max_turns_continue")
    e.store.mark_good("T-2")
    assert e.store.db.execute("SELECT quality FROM runs WHERE id=?", (r,)).fetchone()[0] is None


def test_overhead_models_section(cfg):
    e = _e(cfg)
    a = e.store.add_run("T-1", "programmer", "opus", escalated=True)
    b = e.store.add_run("T-1", "reviewer", "sonnet")
    e.store.update_run(a, status="finished", cost_usd=3.0)
    e.store.update_run(b, status="finished", cost_usd=1.0)
    m = overhead.report(e.store)["models"]
    assert m["opus_share"] == 0.75 and m["escalated_runs"] == 1 and m["escalated_cost"] == 3.0


def test_reviewer_bounce_floors_builder_not_reviewer(cfg):
    e = _e(cfg)
    t = e.board.create("X", complexity="small")
    e.board.update(t.id, role="reviewer", bounces=cfg.limits.max_bounces - 1)
    e._bounce(e.board.get(t.id), "reviewer rejected the work")
    mt = e.board.get(t.id).meta["min_tiers"]
    assert "builder" in mt and "reviewer" not in mt


# --- T-335: infrastructure failures are not model failures ---

def _start_fails(e):
    def boom(*a, **k):
        raise RuntimeError("docker run failed")
    e.runner.start = boom


def test_could_not_start_twice_keeps_model(cfg, cost_bias):
    e = _e(cfg)
    _start_fails(e)
    t = e.board.create("X", complexity="medium")
    e.board.update(t.id, role="programmer", status="planned")
    for _ in range(2):
        e.try_start(e.board.get(t.id), "programmer")
    t = e.board.get(t.id)
    assert int(t.meta.get("attempts") or 0) == 0 and t.meta["infra_failures"] == 2
    assert e.model_for(t, "programmer") == "sonnet" and not t.meta.get("min_tiers")
    assert "not counted as a failure" in ops.decisions_text(e.store, t.id)


def test_mixed_infra_and_real_failure_does_not_escalate(cfg, cost_bias):
    e = _e(cfg)
    _start_fails(e)
    t = e.board.create("X", complexity="medium")
    e.board.update(t.id, role="programmer", status="planned")
    e.try_start(e.board.get(t.id), "programmer")
    e._fail(e.board.get(t.id), "programmer", "agent said failed")
    t = e.board.get(t.id)
    assert t.meta["attempts"] == 1 and t.status != "backlog"
    assert e.model_for(t, "programmer") == "opus"  # one real failure = the last allowed attempt (T-358); infra ones add nothing
    assert t.meta["infra_failures"] >= 1


def test_three_start_failures_ask_a_human(cfg):
    e = _e(cfg)
    _start_fails(e)
    t = e.board.create("X", complexity="medium")
    e.board.update(t.id, role="programmer", status="planned")
    for _ in range(3):
        e.try_start(e.board.get(t.id), "programmer")
    t = e.board.get(t.id)
    assert t.status == "needs_human" and t.meta["return_to"] == "planned"
    assert not t.meta.get("min_tiers") and not t.meta.get("replans")


def test_replan_after_could_not_start_sets_no_floor(cfg):
    e = _e(cfg)
    t = e.board.create("X", complexity="medium")
    e.board.update(t.id, attempts=2, role="programmer")
    e._replan(e.board.get(t.id), "programmer failed 2 times; last: could not start: docker run failed")
    assert not e.board.get(t.id).meta["min_tiers"]


def test_drop_infra_floors(cfg):
    e = _e(cfg)
    a = e.board.create("A", complexity="medium")
    b = e.board.create("B", complexity="medium")
    c = e.board.create("C", complexity="medium")
    for t in (a, b, c):
        e.board.update(t.id, min_tiers={"programmer": "large"})
    for tid, outcome in ((a.id, "start_failed"), (a.id, "infra"), (b.id, "start_failed"), (b.id, "no_result")):
        rid = e.store.add_run(tid, "programmer", "sonnet")
        e.store.update_run(rid, status="failed", outcome=outcome)
    e.drop_infra_floors()
    assert not e.board.get(a.id).meta["min_tiers"]
    assert e.board.get(b.id).meta["min_tiers"] == {"programmer": "large"}
    assert e.board.get(c.id).meta["min_tiers"] == {"programmer": "large"}
    assert "dropped the large floor of programmer" in ops.decisions_text(e.store, a.id)
    e.board.update(c.id, min_tiers={"programmer": "large"})
    rid = e.store.add_run(c.id, "programmer", "sonnet")
    e.store.update_run(rid, status="failed", outcome="infra")
    e.drop_infra_floors()  # once per process
    assert e.board.get(c.id).meta["min_tiers"] == {"programmer": "large"}


def test_drop_infra_floors_keeps_bounce_floor(cfg):
    e = _e(cfg)
    t = e.board.create("X", complexity="medium")
    e.board.update(t.id, min_tiers={"programmer": "large"})
    rid = e.store.add_run(t.id, "programmer", "sonnet")
    e.store.update_run(rid, status="finished", outcome="success", quality=0)  # bounced run
    rid = e.store.add_run(t.id, "programmer", "sonnet")
    e.store.update_run(rid, status="failed", outcome="start_failed")
    e.drop_infra_floors()
    assert e.board.get(t.id).meta["min_tiers"] == {"programmer": "large"}


def test_retry_resets_infra_failures(cfg):
    e = _e(cfg)
    _start_fails(e)
    t = e.board.create("X", complexity="medium")
    e.board.update(t.id, role="programmer", status="planned")
    for _ in range(3):
        e.try_start(e.board.get(t.id), "programmer")
    assert e.board.get(t.id).status == "needs_human"
    ops.retry(e.board, t.id)
    e.try_start(e.board.get(t.id), "programmer")
    t = e.board.get(t.id)
    assert t.status == "planned" and int(t.meta["infra_failures"]) == 1


def test_replan_keeps_floor_when_reason_mentions_docker(cfg):
    e = _e(cfg)
    t = e.board.create("X", complexity="small")
    e.board.update(t.id, attempts=4, role="programmer")
    e._replan(e.board.get(t.id), "reviewer rejected: docker image lacks git")
    assert e.board.get(t.id).meta["min_tiers"]


# ------------------------------------------------------------------ T-358: out of turns escalates
def test_last_allowed_attempt_runs_one_tier_up(cfg, cost_bias):
    e = _e(cfg)  # defaults: max_attempts 2, escalate_after 2
    t = e.board.create("X", complexity="medium")
    t = e.board.update(t.id, attempts=1)
    model, why, esc = e._model_plan(t, "programmer")
    assert model == "opus" and esc and "last allowed attempt" in why
    t = e.board.create("Y", complexity="small")
    t = e.board.update(t.id, attempts=1)
    assert e._model_plan(t, "reviewer")[0] == "sonnet"


def test_more_attempts_keep_old_steps_until_last(cfg):
    cfg.limits.max_attempts = 4
    e = _e(cfg)
    t = e.board.create("X", complexity="small")
    assert e.model_for(e.board.update(t.id, attempts=1), "programmer") == "haiku"
    assert e.model_for(e.board.update(t.id, attempts=2), "programmer") == "sonnet"
    assert e.model_for(e.board.update(t.id, attempts=3), "programmer") == "sonnet"


def test_top_tier_and_escalate_off_unchanged(cfg):
    e = _e(cfg)
    t = e.board.create("X", complexity="large")
    t = e.board.update(t.id, attempts=1)
    assert e.model_for(t, "planner") == "opus"
    cfg.models.escalate = False
    t = e.board.create("Z", complexity="small")
    assert e.model_for(e.board.update(t.id, attempts=1), "programmer") == "haiku"


def _stall(e, t, role, model):
    from pathlib import Path
    out = Path(e.cfg.repo) / "nonexistent-out"
    run = e.store.run(e.store.add_run(t.id, role, model))
    return e._out_of_turns(t, role, run, type("S", (), {"cost_usd": 0.0})(), out, Path("/nonexistent"), out / "handoff.md")


def test_stalled_haiku_reviewer_next_run_sonnet_and_replan_keeps_floor(cfg):
    e = _e(cfg)
    t = e.board.create("X", complexity="small")
    t = e.board.update(t.id, role="reviewer")
    assert _stall(e, t, "reviewer", "haiku") is True
    t = e.board.get(t.id)
    assert t.meta["min_tiers"]["reviewer"] == "medium" and not t.meta.get("stalled")
    model, why, esc = e._model_plan(t, "reviewer")
    assert model == "sonnet" and esc and "out of turns without progress" in why
    e._replan(t, "reviewer failed 2 times; last: out of turns 2 times without progress")
    t = e.board.get(t.id)
    assert t.meta["min_tiers"]["reviewer"] == "medium"
    assert e.model_for(t, "reviewer") == "sonnet"


def test_stall_on_top_tier_is_not_escalated(cfg):
    e = _e(cfg)
    t = e.board.create("X", complexity="large")
    t = e.board.update(t.id, role="planner")
    assert _stall(e, t, "planner", "opus") is True
    t = e.board.get(t.id)
    assert not t.meta.get("min_tiers") and t.meta["stalled"] == 1
