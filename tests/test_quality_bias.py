"""`models.quality_bias`: the strongest model where code is written and reviewed (T-388)."""

import pytest

from koi import config as config_mod, modelstats, projects, quality_bias, settings
from koi.config import ModelsConfig, _build_models
from koi.role_defaults import _default_routing
from engine_helpers import happy_agent, make_engine
from test_escalation_reason import _review, _run


def seed(store, role, size, model, n=8, cost=0.1, risk="normal"):
    for _ in range(n):
        rid = store.add_run("T-0", role, model, complexity=size, risk=risk, tool="claude")
        store.db.execute("UPDATE runs SET quality=1, cost_usd=?, status='finished' WHERE id=?", (cost, rid))
    store.db.commit()


def quality(cfg):
    cfg.models = _build_models({"quality_bias": "quality"})
    return cfg


def engine(cfg, roll=1.0):
    e = make_engine(cfg, happy_agent)
    e._explore_roll = lambda: roll
    return e


@pytest.mark.parametrize("bias, medium, large", [("cost", False, False), ("balanced", False, True), ("quality", True, True)])
def test_lifted_cells(bias, medium, large):
    for role in ("builder", "reviewer", "reviewer"):
        assert [quality_bias.lifted(bias, role, s) for s in ("small", "medium", "large")] == [False, medium, large]
    assert not any(quality_bias.lifted(bias, r, "large") for r in ("uiux", "resolver", "architect"))


def test_balanced_lifts_a_sensitive_medium_build():
    assert [(b, r, s) for b in quality_bias.BIASES for r in _default_routing() for s in ("small", "medium", "large")
            if quality_bias.lifted(b, r, s, "sensitive") != quality_bias.lifted(b, r, s)] == [("balanced", "builder", "medium")]


START = {"quality": ("sonnet", "opus", "opus"), "balanced": ("sonnet", "sonnet", "opus"),
         "cost": ("sonnet", "sonnet", "sonnet")}


@pytest.mark.parametrize("bias", quality_bias.BIASES)
def test_the_model_a_build_starts_on(cfg, bias):
    """The table of docs/workflow.md; a ticket without a size counts as medium."""
    cfg.models = _build_models({"quality_bias": bias})
    e = engine(cfg)
    small, normal, sensitive = START[bias]
    for meta, want in (({"complexity": "small"}, small), ({"complexity": "medium"}, normal), ({}, normal),
                       ({"complexity": "medium", "risk": "sensitive"}, sensitive), ({"risk": "sensitive"}, sensitive)):
        t = e.board.create("X", **meta)
        assert e.model_for(t, "builder") == want, meta
        seed(e.store, "builder", "medium", "haiku", n=1)  # one run decides nothing
        shown = modelstats.default_model(cfg, "claude", "builder", meta.get("complexity", "medium"), meta.get("risk", "normal"))
        assert shown == want, meta


def test_the_default_is_balanced_and_a_set_value_stays(cfg):
    assert quality_bias.DEFAULT == ModelsConfig().quality_bias == _build_models({}).quality_bias == "balanced"
    assert cfg.models.quality_bias == "balanced"
    m = ModelsConfig()
    assert (m.sensitive_routing, m.routing) == (_build_models({}).sensitive_routing, _build_models({}).routing)
    for bias in ("quality", "cost"):
        assert _build_models({"quality_bias": bias}).quality_bias == bias


@pytest.mark.parametrize("roll", [1.0, 0.0])
def test_learning_never_lowers_a_sensitive_build_under_balanced(cfg, roll):
    e = engine(cfg, roll)
    seed(e.store, "builder", "medium", "sonnet", risk="sensitive")
    t = e.board.create("X", complexity="medium", risk="sensitive")
    want = ("opus", "default routing: builder medium/sensitive → opus (quality_bias balanced)")
    assert e.choose_model(t, "builder") == want
    seed(e.store, "builder", "medium", "opus", cost=9.0, risk="sensitive")
    assert e.choose_model(t, "builder") == want
    (pick,) = modelstats.report(e.store, cfg)["picks"]
    assert (pick["model"], pick["default"], pick["reason"]) == ("opus", "opus", "default routing: quality_bias balanced → opus")
    assert e.model_for(t, "reviewer") == "sonnet"  # reviews are lifted on large tickets only


def test_a_normal_build_under_balanced_moves_up_after_repeated_failures(cfg):
    e = engine(cfg)
    seed(e.store, "builder", "medium", "sonnet")
    t = e.board.create("X", complexity="medium")
    got = [e.choose_model(e.board.update(t.id, bounces=n), "builder")[0] for n in range(3)]
    assert got == ["sonnet", "sonnet", "opus"] and cfg.models.escalate_after == 2


def test_apply_routing_copies_and_lifts():
    base = _default_routing()
    out = quality_bias.apply_routing(base, "quality")
    assert out["reviewer"] == out["reviewer"] == {"small": "small", "medium": "large", "large": "large"}
    assert base == _default_routing() and quality_bias.apply_routing(base, "cost") == base
    assert {r: out[r] for r in ("uiux", "resolver", "architect")} == \
        {r: base[r] for r in ("uiux", "resolver", "architect")}


def test_config_default_and_validation():
    assert ModelsConfig().routing == _build_models({}).routing == quality_bias.apply_routing(_default_routing(), "balanced")
    assert _build_models({"quality_bias": "cost"}).routing == _default_routing()
    for bad in ("best", None, 1, ["cost"]):
        with pytest.raises(ValueError, match="models.quality_bias must be one of cost, balanced, quality"):
            _build_models({"quality_bias": bad})
    with pytest.raises(ValueError, match="unknown ModelsConfig keys: cost_routing"):
        _build_models({"cost_routing": {}})


def test_quality_models_per_role_and_size(cfg):
    e = engine(quality(cfg))
    small, medium = (e.board.create(s, complexity=s) for s in ("small", "medium"))
    assert e.choose_model(medium, "reviewer") == \
        ("opus", "default routing: reviewer medium/normal → opus (quality_bias quality)")
    assert e.model_for(medium, "reviewer") == e.model_for(medium, "builder") == "opus"
    assert e.model_for(small, "reviewer") == e.model_for(small, "reviewer") == "haiku"
    assert e.model_for(medium, "uiux") == "sonnet"


def test_balanced_lifts_normal_work_only_when_large(cfg):
    e = engine(cfg)
    assert [e.model_for(e.board.create(s, complexity=s), "reviewer") for s in ("medium", "large")] == ["sonnet", "opus"]
    assert [e.model_for(e.board.create(s, complexity=s), "builder") for s in ("medium", "large")] == ["sonnet", "opus"]


@pytest.mark.parametrize("roll", [1.0, 0.0])
@pytest.mark.parametrize("role", ["builder", "reviewer", "reviewer"])
def test_learning_never_goes_below_a_lifted_tier(cfg, role, roll):
    e = engine(quality(cfg), roll)
    seed(e.store, role, "medium", "sonnet")
    assert e.model_for(t := e.board.create("X", complexity="medium"), role) == "opus"  # opus unknown yet
    seed(e.store, role, "medium", "opus", cost=2.0)
    assert e.model_for(t, role) == "opus"
    pick = modelstats.report(e.store, cfg)["picks"][0]
    assert pick["model"] == "opus" and "quality_bias quality" in pick["reason"]
    cfg.models = _build_models({"quality_bias": "cost"})
    assert e.model_for(t, role) == modelstats.report(e.store, cfg)["picks"][0]["model"] == "sonnet"


def test_routing_set_by_the_user_wins(cfg):
    cfg.models = _build_models({"quality_bias": "quality", "routing": {"reviewer": {"medium": "medium"}}})
    e = engine(cfg)
    t = e.board.create("X", complexity="medium")
    assert e.choose_model(t, "reviewer") == ("sonnet", "default routing: reviewer medium/normal → sonnet")
    seed(e.store, "reviewer", "medium", "sonnet", cost=1.0)
    seed(e.store, "reviewer", "medium", "haiku")
    assert e.model_for(t, "reviewer") == "haiku"  # and learning works there as before
    assert e.model_for(t, "builder") == "opus"


def test_setting_moves_the_shown_routing_default(repo, tmp_path, monkeypatch):
    monkeypatch.setenv("KOI_HOME", str(tmp_path / "koi"))
    projects.init_project(repo, "demo")
    key = "models.routing.reviewer.medium"
    assert settings.find("models.quality_bias").choices == quality_bias.BIASES
    assert settings.resolve("demo", key)["value"] == "medium" == settings.get("global_default", None, key)["default"]
    assert settings.resolve("demo", key.replace("medium", "large"))["value"] == "large"
    settings.set_value("global_default", None, "models.quality_bias", "cost")
    assert settings.resolve("demo", key.replace("medium", "large"))["value"] == "medium"
    settings.set_value("project", "demo", "models.quality_bias", "quality")
    assert settings.resolve("demo", key)["default"] == "large"
    settings.set_value("project", "demo", key, "medium")
    assert config_mod.load("demo").models.routing["reviewer"]["medium"] == "medium"
    with pytest.raises(ValueError):
        settings.set_value("project", "demo", "models.quality_bias", "best")


# ------------------------------------------------ a small share of lifted builds tries the medium tier (T-581)
def explorer(cfg, roll=0.0, sonnet=0):
    """An engine with `quality` that knows opus well for normal medium builds."""
    e = engine(quality(cfg), roll)
    seed(e.store, "builder", "medium", "opus", cost=2.0)
    if sonnet:
        seed(e.store, "builder", "medium", "sonnet", n=sonnet)
    return e


def plan(e, t, role="builder", tool="claude"):
    return e._model_plan(e.board.get(t.id), role, tool)


def test_a_first_normal_medium_build_explores_below_the_rate(cfg):
    e = explorer(cfg)
    t = e.board.create("X", complexity="medium")
    assert plan(e, t) == ("sonnet", "explore: sonnet instead of opus (100%, n=8) to gather data", False)
    assert plan(e, e.board.create("Bug", complexity="medium", kind="bug"))[0] == "sonnet"
    for roll, model in ((0.099, "sonnet"), (0.1, "opus"), (1.0, "opus")):
        e._explore_roll = lambda: roll
        assert plan(e, t)[0] == model
    assert modelstats.report(e.store, cfg)["picks"][0]["model"] == "opus"  # shown without a roll


@pytest.mark.parametrize("meta", [
    {"risk": "sensitive"}, {"complexity": "small"}, {"complexity": "large"}, {"attempts": 1}, {"bounces": 1}, {"replans": 1},
    {"kind": "bug", "attempts": 1}, {"continuations": 1}, {"conflicts": 1}, {"min_tiers": {"builder": "small"}}])
def test_what_never_explores(cfg, meta):
    e = explorer(cfg)
    for size in ("small", "large"):
        seed(e.store, "builder", size, "opus")
    seed(e.store, "builder", "small", "sonnet")  # small builds are not lifted: known, so nothing to explore there
    seed(e.store, "builder", "small", "haiku", n=5)
    e.store.db.execute("INSERT INTO runs (ticket_id, role, model, complexity, risk, tool, quality, status, started_at)"
                       " SELECT ticket_id, role, model, complexity, 'sensitive', tool, quality, status, started_at FROM runs"
                       " WHERE model = 'opus'")
    t = e.board.create("X", **{"complexity": "medium", **meta})
    assert not plan(e, t)[1].startswith("explore:")
    if meta.get("complexity") != "small":
        assert plan(e, t)[0] == "opus" or meta.get("risk") == "sensitive"


def test_reviewer_other_tools_and_learning_off_never_explore(cfg):
    e = explorer(cfg)
    seed(e.store, "reviewer", "medium", "opus")
    t = e.board.create("X", complexity="medium")
    assert plan(e, t, "reviewer")[0] == "opus"
    assert not plan(e, t, tool="codex")[1].startswith("explore:")  # no names
    cfg.models.learning.enabled = False
    assert plan(e, t)[0] == "opus"
    cfg.models.learning.enabled = True
    cfg.models.small = "sonnet"  # two different models only
    assert plan(e, t)[0] == "opus"


@pytest.mark.parametrize("outcome, model", [("success", "opus"), ("error", "opus"), ("host_restart", "sonnet"), ("limit", "sonnet")])
def test_a_ticket_that_was_built_before_does_not_explore(cfg, outcome, model):
    e = explorer(cfg)  # `koi retry` resets the counts, so only the earlier run tells
    t = e.board.create("X", complexity="medium")
    e.store.update_run(_run(e, t, "builder")[0], outcome=outcome)
    assert plan(e, t)[0] == model


def test_it_stops_at_min_samples_and_the_default_stays(cfg):
    e = explorer(cfg, sonnet=4)
    t = e.board.create("X", complexity="medium")
    assert plan(e, t)[0] == "sonnet"
    seed(e.store, "builder", "medium", "sonnet", n=1)
    assert plan(e, t) == ("opus", "default routing: builder medium/normal → opus (quality_bias quality)", False)


@pytest.mark.parametrize("review", [{}, {"finding_kinds": ["docs"], "blocking_kind": "docs"}])
def test_a_rejected_explored_build_goes_to_the_strongest_tier(cfg, review):
    e = explorer(cfg)
    t = e.board.create("X", complexity="medium")
    assert _run(e, t, "builder")[1] == "sonnet"
    _review(e, t, **review)
    model, reason, _ = plan(e, t)
    assert model == "opus" and not reason.startswith("small fix:")


def test_a_failed_explored_build_goes_to_the_strongest_tier(cfg):
    e = explorer(cfg)
    t = e.board.create("X", complexity="medium")
    e.store.update_run(_run(e, t, "builder")[0], status="failed", outcome="no_result")
    e.board.update(t.id, attempts=1)
    assert plan(e, t)[0] == "opus"


def test_builder_routing_set_by_the_user_wins_with_every_bias(cfg):
    for bias in quality_bias.BIASES:
        for tier, model in (("medium", "sonnet"), ("large", "opus")):
            cfg.models = _build_models({"quality_bias": bias, "routing": {"builder": {"medium": tier}}})
            e = engine(cfg)
            for risk in ("normal", "sensitive"):
                assert e.model_for(e.board.create("X", complexity="medium", risk=risk), "builder") == model
