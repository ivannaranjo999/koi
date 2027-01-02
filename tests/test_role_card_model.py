"""The Model row of `koi get role` is the engine's own choice for a first run (T-688)."""
import pytest

from koi import damage_report, modelstats, skills
from koi.config_models import TIERS, shown
from koi.engine_parts.models import FirstRun
from koi.views import role_card
from koi.workflow import Stage
from test_quality_bias import engine, seed


def learned(store):
    """Enough history that the builder's small tickets and the architect would move to another model."""
    for role in ("builder", "architect"):
        for model, cost in (("haiku", 0.1), ("sonnet", 1.0), ("opus", 9.0)):
            for size in TIERS:
                seed(store, role, size, model, cost=cost)


@pytest.mark.parametrize("role", ["builder", "reviewer", "resolver", "architect", "custom"])
def test_the_card_plans_a_first_run_like_the_engine(cfg, role):
    e = engine(cfg)
    learned(e.store)
    first = FirstRun(cfg, e.store, e.board)
    for size in TIERS:
        t = e.board.create("X", complexity=size)
        assert first.plan(role, Stage(id="x"), size) == e._model_plan(t, role)[:2]
    if role == "builder":
        assert first.plan(role, Stage(id="x"), "small")[1].startswith("learned: haiku")


def test_learning_leaves_the_architecture_review_alone(cfg):
    e = engine(cfg)
    learned(e.store)
    opus = cfg.models.large
    assert FirstRun(cfg, e.store, e.board).plan("architect", Stage(id="x"), "medium")[0] == opus
    picks = {p["model"] for p in modelstats.report(e.store, cfg)["picks"] if p["role"] == "architect"}
    assert picks == {shown(opus, "claude")}


def test_a_card_writes_no_event_when_learning_fails(cfg, monkeypatch):
    e = engine(cfg)

    def broken(*a, **kw):
        raise RuntimeError("no")

    monkeypatch.setattr(damage_report, "harm", broken)
    monkeypatch.setattr(modelstats, "scores", broken)
    before = e.store.db.total_changes
    assert FirstRun(cfg, e.store, e.board).plan("builder", Stage(id="x"), "small")[0] == "sonnet"
    assert e.store.db.total_changes == before


def test_every_stage_line_names_the_design_guide(cfg, monkeypatch):
    e = engine(cfg)
    monkeypatch.setattr(skills, "discover", lambda: {"a": None})
    cfg.workflow.get("in_progress").skills = ["a"]
    lines = dict(role_card._runs(cfg, e.store, e.board, "builder"))["Skills"]
    assert len(lines) > 1 and all("frontend-design" in ln for ln in lines)
