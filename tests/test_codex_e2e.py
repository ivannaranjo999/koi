"""Stages run for real on `tool: codex` and `fallback_tool: codex`: LocalRunner and a fake `codex`, no account."""

import os
from pathlib import Path

import pytest

from koi import config as config_mod, modelstats, paths
from koi.runners.local import LocalRunner

from codex_e2e_helpers import FAKE_DIR, assert_codex_run, codex_engine, planned, run_stage, seen_by_codex
from engine_helpers import FixedBudget


@pytest.fixture(autouse=True)
def fake_codex(monkeypatch):
    monkeypatch.setenv("PATH", f"{FAKE_DIR}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.delenv("FAKE_CODEX_FAIL", raising=False)


def test_fake_codex_is_executable():
    assert os.access(FAKE_DIR / "codex", os.X_OK)


def test_project_tool_codex_runs_a_stage(cfg):
    cfg.tool = "codex"
    cfg.models.small = cfg.models.medium = cfg.models.large = "gpt-test"
    e = codex_engine(cfg, LocalRunner())
    t = planned(e)
    run = run_stage(e, t.id)
    assert_codex_run(run)
    assert run["fallback"] is None
    seen = seen_by_codex(run)
    assert seen["model"] == "gpt-test" and seen["argv"][-1] == "-"
    ticket = e.board.get(t.id)
    assert ticket.status not in ("planned", "needs_human") and ticket.meta.get("branch")


def test_claude_tier_names_are_not_passed_to_codex(cfg):
    cfg.tool = "codex"
    e = codex_engine(cfg, LocalRunner())
    run = run_stage(e, planned(e).id)
    assert_codex_run(run)
    assert "--model" not in seen_by_codex(run)["argv"]


def test_fallback_runs_on_codex_while_gate_closed(cfg):
    cfg.fallback_tool, cfg.fallback_stages = "codex", ["planned"]
    e = codex_engine(cfg, LocalRunner(), FixedBudget(0))
    t = planned(e)
    run = run_stage(e, t.id)
    assert_codex_run(run)
    assert run["fallback"] == 1
    assert e.board.get(t.id).status != "planned"
    assert any(ev["kind"] == "fallback" for ev in e.store.events(50))
    # nothing for Claude's model learning or turn caps, even once the run is judged
    e.store.db.execute("UPDATE runs SET quality = 1 WHERE id = ?", (run["id"],))
    assert modelstats.scores(e.store) == {} and modelstats.out_of_turns(e.store) == {}


def test_failed_fallback_retries_on_the_primary_tool(cfg, monkeypatch):
    monkeypatch.setenv("FAKE_CODEX_FAIL", "1")
    cfg.fallback_tool, cfg.fallback_stages = "codex", ["planned"]
    budget = FixedBudget(0)
    e = codex_engine(cfg, LocalRunner(), budget)
    t = planned(e)
    run = run_stage(e, t.id)
    assert (run["status"], run["fallback"]) == ("failed", 1)

    e.tick()  # the gate is still closed: codex is not tried again
    assert len(e.store.runs(t.id)) == 1

    budget.allowed = 2
    e.store.set("paused_until", None)
    started = []
    monkeypatch.setattr(e.runner, "start", lambda spec: started.append(spec.tool) or "pid:0")
    e.tick()
    assert started == ["claude"]
    assert e.store.runs(t.id)[0]["fallback"] is None


def test_codex_gets_its_own_credentials_only(cfg, monkeypatch, tmp_path):
    monkeypatch.setenv("KOI_HOME", str(tmp_path / "koi-home"))
    env_file = paths.project_env("test")
    env_file.parent.mkdir(parents=True)
    env_file.write_text("OPENAI_API_KEY=sk-test\nCLAUDE_CODE_OAUTH_TOKEN=claude-test\n")
    cfg.secrets = config_mod.load_secrets("test")
    auth = Path.home() / ".codex" / "auth.json"
    auth.parent.mkdir()
    auth.write_text("{}")
    cfg.tool = "codex"
    e = codex_engine(cfg, LocalRunner())
    seen = seen_by_codex(run_stage(e, planned(e).id))
    assert seen["openai_key_set"] and seen["auth_readable"]
    assert seen["claude_secrets"] == []
