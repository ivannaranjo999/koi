"""Tiers become model names of the tool that runs the ticket (`models.tools`, T-431)."""

import datetime as dt

import pytest
import yaml

from koi import config as config_mod, config_models, modelstats, projects, settings
from koi.config import ModelsConfig, _build_models
from koi.executors.codex import CodexExecutor
from koi.runners import RunSpec, write_script
from koi.workflow import parse_workflow

from engine_helpers import FixedBudget, happy_agent, make_engine

CODEX = {"small": "a", "medium": "b", "large": "c"}


@pytest.fixture
def specs():
    return []


def engine(cfg, specs, budget=None):
    e = make_engine(cfg, lambda role, spec: (specs.append(spec), happy_agent(role, spec)), budget)
    e._explore_roll = lambda: 1.0
    return e


def ticket(e, **meta):
    t = e.board.create("Job", complexity=meta.pop("complexity", "small"))
    return e.board.update(t.id, status="planned", role="programmer", **meta)


def start(e, t, **kw):
    return e.store.run(e.start_run(t, "programmer", **kw))


def history(e, tool, model, good, bad=0, cost=1.0, turns=10):
    for i in range(good + bad):
        rid = e.store.add_run(f"T-{900 + i}", "programmer", model, complexity="medium", risk="normal", tool=tool)
        e.store.update_run(rid, status="finished", outcome="success", quality=int(i < good), cost_usd=cost,
                           num_turns=turns, ended_at=dt.datetime.now(dt.timezone.utc).isoformat())


# ------------------------------------------------------------------ config
def test_old_config_keeps_its_claude_models():
    m = _build_models({"small": "haiku", "medium": "claude-x", "large": "opus"})
    assert m.names() == ["haiku", "claude-x", "opus"] and m.tools == {}
    assert m.names("codex") == ["", "", ""]


def test_tools_override_claude_and_name_other_tools():
    m = _build_models({"tools": {"claude": {"large": "claude-big"}, "codex": {"small": "a", "medium": ""}}})
    assert m.names() == ["haiku", "sonnet", "claude-big"]
    assert m.names("codex") == ["a", "", ""] and not m.can_learn("codex") and m.can_learn()


def test_codex_names_in_the_old_keys_still_work():
    m = ModelsConfig(small="gpt-s")  # the documented way before models.tools
    assert m.names("codex") == ["gpt-s", "", ""]
    m.tools = {"codex": {"large": "c"}}
    assert m.names("codex") == ["", "", "c"]


@pytest.mark.parametrize("raw, words", [
    ({"nope": {"small": "a"}}, "unknown tool 'nope'"),
    ({"command": {"small": "a"}}, "unknown tool 'command'"),
    ({"codex": {"huge": "a"}}, "unknown tier 'huge'"),
    ({"codex": {"small": 5}}, "models.tools.codex.small"),
    ({"codex": "a"}, "models.tools.codex must be a mapping"),
    (["codex"], "models.tools must be a mapping"),
])
def test_bad_tools_are_clear_errors(raw, words):
    with pytest.raises(ValueError, match=words):
        _build_models({"tools": raw})


def test_old_imports_still_work():
    for name in ("TIERS", "LearningConfig", "ModelsConfig", "_build_models"):
        assert getattr(config_mod, name) is getattr(config_models, name)
    assert config_mod._default_routing()


def test_settings_for_each_tool(repo, tmp_path, monkeypatch):
    monkeypatch.setenv("KOI_HOME", str(tmp_path / "koi"))
    projects.init_project(repo, "demo")
    assert {f"models.tools.codex.{t}" for t in config_mod.TIERS} <= set(settings.REGISTRY)
    assert not any(k.startswith(("models.tools.claude", "models.tools.command")) for k in settings.REGISTRY)
    assert settings.get("project", "demo", "models.tools.codex.large")["value"] == ""
    settings.set_value("project", "demo", "models.tools.codex.large", "c")
    settings.set_value("project", "demo", "models.tools.local-ai.small", "q")
    assert config_mod.load("demo").models.tools == {"codex": {"large": "c"}, "local-ai": {"small": "q"}}
    path = config_mod.paths.project_config("demo")
    raw = yaml.safe_load(path.read_text())
    raw["models"]["tools"]["codex"]["huge"] = "x"
    path.write_text(yaml.safe_dump(raw))
    with pytest.raises(ValueError, match="unknown tier 'huge'"):
        config_mod.load("demo")


# ------------------------------------------------------------------ engine
def test_codex_without_names_uses_its_default(cfg, specs):
    cfg.tool = "codex"
    e = engine(cfg, specs)
    run = start(e, ticket(e))
    assert run["model"] == "codex default" and specs[0].model == ""
    assert "learning off: codex tiers share one model" in run["model_reason"]
    assert "codex exec" in (sh := write_script(specs[0], "/work").read_text()) and "--model" not in sh
    failed = start(e, ticket(e, attempts=1))  # there is no higher tier to escalate to
    assert failed["model"] == "codex default" and not failed["escalated"]


@pytest.mark.parametrize("model, flag", [("", False), ("codex default", False), ("opus", False), ("a", True)])
def test_codex_model_flag(tmp_path, model, flag):
    spec = RunSpec(run_id=1, ticket_id="T-1", role="programmer", model=model, workdir=tmp_path, tools=[], max_turns=5)
    assert ("--model" in CodexExecutor().script(spec, "/work")) is flag


def test_codex_routing_escalation_and_floor(cfg, cost_bias, specs):
    cfg.tool, cfg.models.tools = "codex", {"codex": CODEX}
    e = engine(cfg, specs)
    assert start(e, ticket(e))["model"] == "a"
    assert start(e, ticket(e, complexity="medium"))["model"] == "b"
    last = start(e, ticket(e, attempts=1))  # the last allowed attempt runs one tier up
    assert last["model"] == "b" and last["escalated"] and last["model_reason"].startswith("escalated: a → b after 1 failed attempt")
    assert start(e, ticket(e, min_tiers={"programmer": "large"}))["model"] == "c"
    assert [s.model for s in specs] == ["a", "b", "b", "c"]
    assert e.choose_model(ticket(e), "programmer")[0] == "a"  # the stage's tool is the default


def test_fixed_tier_names_and_other_names(cfg, specs):
    cfg.tool, cfg.models.tools = "codex", {"codex": CODEX}
    e = engine(cfg, specs)
    assert start(e, ticket(e, model="large"))["model"] == "c"
    assert start(e, ticket(e, model="gpt-own"))["model"] == "gpt-own"
    cfg.roles["programmer"].model = "medium"
    assert start(e, ticket(e))["model"] == "b"


def test_stage_model_uses_the_stage_tool(cfg, specs):
    cfg.models.tools = {"codex": CODEX}
    cfg.workflow = parse_workflow([
        {"id": "backlog", "title": "Ideas", "kind": "human", "on_pass": "planned"},
        {"id": "planned", "title": "Build", "kind": "agent", "roles": ["programmer"], "tool": "codex",
         "model": "large", "on_pass": "done"},
        {"id": "done", "title": "Done", "kind": "automatic"}])
    e = engine(cfg, specs)
    assert start(e, ticket(e))["model"] == "c" and specs[0].tool == "codex"


def test_fallback_uses_the_names_of_the_fallback_tool(cfg, specs):
    cfg.models.tools = {"codex": CODEX}
    cfg.fallback_tool, cfg.fallback_stages = "codex", ["planned"]
    e = engine(cfg, specs, FixedBudget(0))
    t = ticket(e)
    e.tick()
    run = e.store.runs(t.id)[0]
    assert (run["fallback"], run["tool"], run["model"]) == (1, "codex", "b")  # a small ticket of the builder: medium
    assert start(e, ticket(e))["model"] == "haiku"  # the primary tool keeps Claude's names


def test_local_ai_tiers_and_default(cfg, cost_bias, specs):
    cfg.tool, cfg.local.model, cfg.models.tools = "local-ai", "base", {"local-ai": {"medium": "bigger"}}
    e = engine(cfg, specs)
    assert start(e, ticket(e))["model"] == "base"
    assert start(e, ticket(e, complexity="medium"))["model"] == "bigger"
    assert start(e, ticket(e, model="opus"))["model"] == "base"


def test_resolver_and_stall_use_the_tool(cfg, specs):
    cfg.tool, cfg.models.tools = "codex", {"codex": CODEX}
    e = engine(cfg, specs)
    t = ticket(e)
    assert [e._resolver_model(t, n) for n in (0, 1)] == ["a", "b"]
    up = e._stall_escalation(t, "programmer", {"model": "a", "tool": "codex"})
    assert up[0] == {"programmer": "medium"} and up[2:] == ("b", "a")
    assert e._stall_escalation(t, "programmer", {"model": "codex default", "tool": "codex"}) is None
    assert e._stall_escalation(t, "programmer", {"model": "haiku", "tool": None})[2] == "sonnet"


def test_stall_escalation_reads_a_store_row(cfg, specs):
    """With the run as the store returns it (a row, not a dict)."""
    cfg.tool, cfg.models.tools = "codex", {"codex": CODEX}
    e = engine(cfg, specs)
    t = ticket(e)
    start(e, t)
    run = e.store.runs(t.id)[0]
    assert e._stall_escalation(e.board.get(t.id), "programmer", run)[2:] == ("b", "a")


# ------------------------------------------------------------------ learning
def test_learning_stays_within_the_tool(cfg, cost_bias, specs):
    cfg.models.tools = {"codex": CODEX}
    e = engine(cfg, specs)
    history(e, "codex", "a", good=8, cost=0.1)
    history(e, "codex", "b", good=8, cost=1.0)
    t = ticket(e, complexity="medium")
    assert e._model_plan(t, "programmer", "codex")[0] == "a"
    assert e._model_plan(t, "programmer", "codex")[1].startswith("learned:")
    assert e._model_plan(t, "programmer")[:2] == ("sonnet", "default routing: programmer medium/normal → sonnet")
    picks = {p["tool"]: p["model"] for p in modelstats.report(e.store, cfg)["picks"]}
    assert picks == {"codex": "a"}


def test_same_model_names_in_two_tools_do_not_mix(cfg, cost_bias, specs):
    cfg.models.tools = {"codex": {"small": "haiku", "medium": "sonnet", "large": "opus"}}
    e = engine(cfg, specs)
    history(e, "codex", "haiku", good=8, cost=0.1)
    history(e, "codex", "sonnet", good=8)
    assert e._model_plan(ticket(e, complexity="medium"), "programmer")[0] == "sonnet"


def test_learning_is_off_without_three_distinct_names(cfg, cost_bias, specs):
    cfg.models.tools = {"codex": {"small": "a", "medium": "b", "large": "b"}}
    e = engine(cfg, specs)
    history(e, "codex", "a", good=8, cost=0.1)
    history(e, "codex", "b", good=8)
    model, why, _ = e._model_plan(ticket(e, complexity="medium"), "programmer", "codex")
    assert model == "b" and "learning off" in why
    pick = modelstats.report(e.store, cfg)["picks"][0]
    assert pick["model"] == "b" and "learning off" in pick["reason"]


def test_turn_cap_learns_per_tool(cfg, specs):
    e = engine(cfg, specs)
    history(e, "codex", "a", good=6, turns=60)
    assert modelstats.turn_cap(e.store, "programmer", "medium", 30, cfg.limits)[1].startswith("no history")
    assert modelstats.turn_cap(e.store, "programmer", "medium", 30, cfg.limits, tool="codex")[0] == 75
