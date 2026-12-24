"""`models.quality_bias`: the strongest model where code is written and reviewed (T-388)."""

import pytest

from koi import config as config_mod, modelstats, projects, quality_bias, settings
from koi.config import ModelsConfig, _build_models, _default_routing
from engine_helpers import happy_agent, make_engine


def seed(store, role, size, model, n=8, cost=0.1):
    for _ in range(n):
        rid = store.add_run("T-0", role, model, complexity=size, risk="normal", tool="claude")
        store.db.execute("UPDATE runs SET quality=1, cost_usd=?, status='finished' WHERE id=?", (cost, rid))
    store.db.commit()


def engine(cfg, roll=1.0):
    e = make_engine(cfg, happy_agent)
    e._explore_roll = lambda: roll
    return e


@pytest.mark.parametrize("bias, medium, large", [("cost", False, False), ("balanced", False, True), ("quality", True, True)])
def test_lifted_cells(bias, medium, large):
    for role in ("builder", "programmer", "reviewer"):
        assert [quality_bias.lifted(bias, role, s) for s in ("small", "medium", "large")] == [False, medium, large]
    assert not any(quality_bias.lifted(bias, r, "large") for r in ("planner", "uiux", "tester", "resolver"))


def test_apply_routing_copies_and_lifts():
    base = _default_routing()
    out = quality_bias.apply_routing(base, "quality")
    assert out["programmer"] == out["reviewer"] == {"small": "small", "medium": "large", "large": "large"}
    assert base == _default_routing() and quality_bias.apply_routing(base, "cost") == base
    assert {r: out[r] for r in ("planner", "uiux", "tester", "resolver")} == \
        {r: base[r] for r in ("planner", "uiux", "tester", "resolver")}


def test_config_default_and_validation():
    assert ModelsConfig().routing == _build_models({}).routing == quality_bias.apply_routing(_default_routing(), "quality")
    assert _build_models({"quality_bias": "cost"}).routing == _default_routing()
    for bad in ("best", None, 1, ["cost"]):
        with pytest.raises(ValueError, match="models.quality_bias must be one of cost, balanced, quality"):
            _build_models({"quality_bias": bad})
    with pytest.raises(ValueError, match="unknown ModelsConfig keys: cost_routing"):
        _build_models({"cost_routing": {}})


def test_default_models_per_role_and_size(cfg):
    e = engine(cfg)
    small, medium = (e.board.create(s, complexity=s) for s in ("small", "medium"))
    assert e.choose_model(medium, "programmer") == \
        ("opus", "default routing: programmer medium/normal → opus (quality_bias quality)")
    assert e.model_for(medium, "reviewer") == e.model_for(medium, "builder") == "opus"
    assert e.model_for(small, "programmer") == e.model_for(small, "reviewer") == e.model_for(medium, "tester") == "haiku"
    assert e.model_for(medium, "planner") == e.model_for(medium, "uiux") == "sonnet"


def test_balanced_lifts_only_large(cfg):
    cfg.models = _build_models({"quality_bias": "balanced"})
    e = engine(cfg)
    assert [e.model_for(e.board.create(s, complexity=s), "reviewer") for s in ("medium", "large")] == ["sonnet", "opus"]


@pytest.mark.parametrize("roll", [1.0, 0.0])
@pytest.mark.parametrize("role", ["builder", "programmer", "reviewer"])
def test_learning_never_goes_below_a_lifted_tier(cfg, role, roll):
    e = engine(cfg, roll)
    seed(e.store, role, "medium", "sonnet")
    assert e.model_for(t := e.board.create("X", complexity="medium"), role) == "opus"  # opus unknown yet
    seed(e.store, role, "medium", "opus", cost=2.0)
    assert e.model_for(t, role) == "opus"
    pick = modelstats.report(e.store, cfg)["picks"][0]
    assert pick["model"] == "opus" and "quality_bias quality" in pick["reason"]
    cfg.models = _build_models({"quality_bias": "cost"})
    assert e.model_for(t, role) == modelstats.report(e.store, cfg)["picks"][0]["model"] == "sonnet"


def test_routing_set_by_the_user_wins(cfg):
    cfg.models = _build_models({"routing": {"programmer": {"medium": "medium"}}})
    e = engine(cfg)
    t = e.board.create("X", complexity="medium")
    assert e.choose_model(t, "programmer") == ("sonnet", "default routing: programmer medium/normal → sonnet")
    seed(e.store, "programmer", "medium", "sonnet", cost=1.0)
    seed(e.store, "programmer", "medium", "haiku")
    assert e.model_for(t, "programmer") == "haiku"  # and learning works there as before
    assert e.model_for(t, "reviewer") == "opus"


def test_setting_moves_the_shown_routing_default(repo, tmp_path, monkeypatch):
    monkeypatch.setenv("KOI_HOME", str(tmp_path / "koi"))
    projects.init_project(repo, "demo")
    key = "models.routing.programmer.medium"
    assert settings.find("models.quality_bias").choices == quality_bias.BIASES
    assert settings.resolve("demo", key)["value"] == "large" == settings.get("global_default", None, key)["default"]
    settings.set_value("global_default", None, "models.quality_bias", "cost")
    assert settings.resolve("demo", key)["value"] == "medium"
    settings.set_value("project", "demo", "models.quality_bias", "quality")
    assert settings.resolve("demo", key)["default"] == "large"
    settings.set_value("project", "demo", key, "medium")
    assert config_mod.load("demo").models.routing["programmer"]["medium"] == "medium"
    with pytest.raises(ValueError):
        settings.set_value("project", "demo", "models.quality_bias", "best")
