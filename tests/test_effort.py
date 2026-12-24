"""Thinking effort per role and ticket size (T-393)."""

import datetime as dt
import json
import types

import pytest

from koi import config as config_mod, effort, effortstats, modelstats, release, settings
from koi.executors.claude import ClaudeExecutor
from koi.executors.codex import CodexExecutor
from koi.release import ask_model  # the real one: conftest replaces `release.ask_model` in every test
from koi.runners import RunSpec
from koi.store import Store
from koi.views import models as models_view, ticket as ticket_view
from koi.web.api_board import run_row
from test_engine import happy_agent, make_engine
from test_modelstats import test_old_database_is_migrated as migrated


def spec(tmp_path, **kw):
    return RunSpec(1, "T-001", "programmer", "sonnet", tmp_path, ["Read"], 5, **kw)


def test_claude_gets_the_flag_only_when_set_and_codex_never(tmp_path):
    ex = ClaudeExecutor()
    assert "--effort" not in ex.script(spec(tmp_path), "/w")
    assert " --effort high " in ex.script(spec(tmp_path, effort="high"), "/w")
    assert "effort" not in CodexExecutor().script(spec(tmp_path, tool="codex", effort="high"), "/w")


@pytest.mark.parametrize("role,size,kw,want", [
    ("programmer", "small", {}, "low"), ("programmer", "medium", {}, "default"), ("programmer", "large", {}, "default"),
    ("tester", "large", {}, "low"), ("reviewer", "medium", {}, "default"), ("resolver", "small", {}, "default"),
    ("planner", "medium", {}, "default"), ("planner", "large", {}, "high"),
    ("planner", "small", {"bug": True}, "high"), ("programmer", "small", {"bug": True}, "low"),
    ("programmer", "small", {"sensitive": True}, "default"), ("tester", "small", {"escalated": True}, "default"),
    ("planner", "large", {"sensitive": True, "escalated": True}, "high"),
])
def test_default_levels(role, size, kw, want):
    assert effort.pick(effort.default_table(), role, size, **kw) == want


def test_config_overrides_and_validation():
    m = config_mod._build_models({"effort": {"reviewer": {"large": "xhigh"}, "planner": {"bug": "default"}}})
    assert m.effort["reviewer"] == {"small": "low", "medium": "default", "large": "xhigh"}
    assert m.effort["planner"]["bug"] == "default" and m.effort["planner"]["large"] == "high"
    assert config_mod._build_models({}).effort == effort.default_table()
    for bad in ({"nobody": {"small": "low"}}, {"tester": {"small": "ultra"}}, {"tester": {"bug": "low"}},
                {"tester": "low"}, "low"):
        with pytest.raises(ValueError, match="models.effort"):
            config_mod._build_models({"effort": bad})


def test_settings_match_the_default_table():
    keys = {k for k in settings.REGISTRY if k.startswith("models.effort.")}
    table = effort.default_table()
    assert keys == {f"models.effort.{r}.{s}" for r in table for s in table[r]}
    assert settings.REGISTRY["models.effort.planner.bug"].default == "high"
    assert settings.label_for("models.effort.planner.bug") == "Planner, bugs: thinking effort"


def start(e, role, **meta):
    rid = e.start_run(e.board.create("X", role=role, **meta), role)
    return e.store.run(rid), e.runner


def test_engine_records_and_passes_the_effort(cfg):
    e = make_engine(cfg, happy_agent)
    specs = []
    real = e.runner.start
    e.runner.start = lambda s: (specs.append(s), real(s))[1]
    assert start(e, "programmer", complexity="small")[0]["effort"] == "low"
    assert start(e, "programmer", complexity="medium")[0]["effort"] == "default"
    assert start(e, "programmer", complexity="small", risk="sensitive")[0]["effort"] == "default"
    assert start(e, "planner", complexity="small", kind="bug")[0]["effort"] == "high"
    assert start(e, "programmer", complexity="small", attempts=1)[0]["effort"] == "default"  # escalated
    assert [s.effort for s in specs] == ["low", "", "", "high", ""]
    started = [r["message"] for r in e.store.db.execute("SELECT message FROM events WHERE kind = 'run_started' ORDER BY id")]
    assert ", low effort, " in started[0] and "effort" not in started[1]


def test_tool_without_levels_records_nothing(cfg):
    e = make_engine(cfg, happy_agent)
    t = e.board.create("X", role="programmer", complexity="small")
    assert e._effort(t, "programmer", "codex") is None and e._effort(t, "programmer", "claude") == "low"


def add(store, level, good, bad, tokens, role="programmer", cx="small", tid="T-1", **kw):
    for i in range(good + bad):
        rid = store.add_run(tid, role, "sonnet", complexity=cx, risk="normal", effort=level, **kw)
        store.update_run(rid, status="finished", cost_usd=0.5, input_tokens=tokens)
        store.set_quality(rid, 1 if i < good else 0)


def sugg(store, cfg, **kw):
    return {s["key"] for s in effortstats.report(store, cfg, **kw)["suggestions"]}


def test_stats_compare_levels_and_count_old_runs_as_default(tmp_path, cfg):
    s = Store(tmp_path / "k.db")
    add(s, None, 9, 1, 1000)  # before T-393
    add(s, "low", 6, 4, 400)
    add(s, "low", 0, 9, 1, escalated=True)
    add(s, None, 5, 0, 1, tool="codex")
    base, low = effortstats.rows(s)
    assert (base["effort"], base["judged"], base["sent_back"], base["success_rate"]) == ("default", 10, 1, 0.9)
    assert (low["effort"], low["sent_back"], low["avg_tokens"], low["avg_cost"]) == ("low", 4, 400, 0.5)
    assert sugg(s, cfg) == {"models.effort.programmer.small"}
    cfg.models.effort["programmer"]["small"] = "default"  # no longer in use: nothing to suggest
    assert sugg(s, cfg) == set()
    later = dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=effortstats.DAYS + 1)
    assert effortstats.rows(s, now=later) == []


@pytest.mark.parametrize("good,tokens,suggested", [(8, 2000, True), (10, 2000, False), (8, 900, False)])
def test_raised_level_must_pay_for_itself(tmp_path, cfg, good, tokens, suggested):
    s = Store(tmp_path / "k.db")
    add(s, "default", 8, 2, 1000, role="planner", cx="medium", tid="T-9")
    add(s, "high", good, 10 - good, tokens, role="planner", cx="medium", tid="T-9")
    assert sugg(s, cfg, bug_ids={"T-9"}) == ({"models.effort.planner.bug"} if suggested else set())
    assert sugg(s, cfg) == set()  # not a bug: planner medium is `default`


def test_too_few_samples_suggest_nothing(tmp_path, cfg):
    s = Store(tmp_path / "k.db")
    add(s, None, 10, 0, 1000)
    add(s, "low", 0, 4, 400)
    assert sugg(s, cfg) == set()


def test_models_view_shows_effort_and_suggestion(tmp_path, cfg):
    s = Store(tmp_path / "k.db")
    add(s, None, 9, 1, 1000)
    add(s, "low", 6, 4, 400)
    rep = modelstats.report(s, cfg)
    json.dumps(rep)
    assert next(p for p in rep["picks"])["effort"] == "low"
    out = models_view.render(rep, True)
    assert "THINKING EFFORT (last 90 days)" in out and "koi config set models.effort.programmer.small default" in out


def test_old_database_gets_the_column(tmp_path):
    migrated(tmp_path)
    assert Store(tmp_path / "old.db").runs()[-1]["effort"] is None


def test_release_model_call_uses_low_effort(monkeypatch):
    calls = []

    def fake_run(argv, **kw):
        calls.append(argv)
        return types.SimpleNamespace(stdout='{"result": "ok"}')

    monkeypatch.setattr(release.subprocess, "run", fake_run)
    assert ask_model("hi", "haiku") == "ok"
    argv = calls[0]
    assert argv[argv.index("--effort") + 1] == "low"


@pytest.mark.parametrize("level,shown", [
    ("high", "last run sonnet, high effort: why"), ("default", "last run sonnet: why"), (None, "last run sonnet: why")])
def test_ticket_views_show_the_effort_of_a_run(cfg, level, shown):
    e = make_engine(cfg, happy_agent)
    t = e.board.create("X", role="programmer")
    rid = e.store.add_run(t.id, "programmer", "sonnet", effort=level, model_reason="why")
    assert run_row(e.store.run(rid))["effort"] == level
    assert shown in ticket_view.render(cfg, e.board, e.store, t.id)
