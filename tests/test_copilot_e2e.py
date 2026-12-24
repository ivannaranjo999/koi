"""Stages run for real on `tool: copilot` and `fallback_tool: copilot`: LocalRunner and a fake `copilot`, no account."""

import json
import os
from pathlib import Path

import pytest

from koi import config as config_mod, executors, paths
from koi.config import McpConfig
from koi.runners.local import LocalRunner

from codex_e2e_helpers import codex_engine as make_engine, planned, run_stage
from engine_helpers import FixedBudget

FAKE_DIR = Path(__file__).resolve().parent / "fixtures" / "fake_copilot"
TOKEN = "github_pat_copilot-VALUE"


@pytest.fixture(autouse=True)
def fake_copilot(monkeypatch):
    monkeypatch.setenv("PATH", f"{FAKE_DIR}{os.pathsep}{os.environ['PATH']}")


def seen(run):
    return json.loads((Path(run["workdir"]) / "out" / "fake-copilot.json").read_text())


def assert_good(run):
    assert (run["tool"], run["status"], run["outcome"]) == ("copilot", "finished", "success")
    assert (run["num_turns"], run["cost_usd"], run["output_tokens"], run["session_id"]) == (1, 0, 0, "fake-session")


def test_project_tool_runs_a_stage(cfg):
    cfg.tool = "copilot"
    cfg.models.tools = {"copilot": dict.fromkeys(("small", "medium", "large"), "claude-sonnet-4.5")}
    e = make_engine(cfg, LocalRunner())
    t = planned(e)
    run = run_stage(e, t.id)
    assert_good(run)
    got = seen(run)
    assert got["model"] == "claude-sonnet-4.5" and got["cwd"] == str(Path(run["workdir"]) / "repo")
    assert e.board.get(t.id).status not in ("planned", "needs_human")


def test_stage_tool_and_claude_tier_names(cfg):
    cfg.workflow.get("planned").tool = "copilot"
    e = make_engine(cfg, LocalRunner())
    run = run_stage(e, planned(e).id)
    assert_good(run)
    assert "--model" not in seen(run)["argv"] and run["model"] == "copilot default"


def test_fallback_runs_while_the_gate_is_closed(cfg):
    cfg.fallback_tool, cfg.fallback_stages = "copilot", ["planned"]
    e = make_engine(cfg, LocalRunner(), FixedBudget(0))
    run = run_stage(e, planned(e).id)
    assert_good(run)
    assert run["fallback"] == 1


@pytest.mark.parametrize("how", ["FAIL", "CUT"])
def test_a_failed_or_cut_off_run_is_a_failure(cfg, monkeypatch, how):
    monkeypatch.setenv(f"FAKE_COPILOT_{how}", "1")
    cfg.tool = "copilot"
    e = make_engine(cfg, LocalRunner())
    run = run_stage(e, planned(e).id)
    assert run["status"] == "failed"


def test_a_run_gets_its_own_token_only(cfg, monkeypatch, tmp_path):
    monkeypatch.setenv("KOI_HOME", str(tmp_path / "koi-home"))
    env_file = paths.project_env("test")
    env_file.parent.mkdir(parents=True)
    env_file.write_text(f"COPILOT_GITHUB_TOKEN={TOKEN}\nOPENAI_API_KEY=sk\nCLAUDE_CODE_OAUTH_TOKEN=c\nGITHUB_TOKEN=g\n")
    cfg.secrets = config_mod.load_secrets("test")
    for name in ("GITHUB_TOKEN", "GH_TOKEN", "COPILOT_HOME", "COPILOT_ALLOW_ALL"):  # the person's own shell
        monkeypatch.setenv(name, "host")
    cfg.tool = "copilot"
    e = make_engine(cfg, LocalRunner())
    run = run_stage(e, planned(e).id)
    assert seen(run)["env"] == ["COPILOT_GITHUB_TOKEN"] and seen(run)["claude_secrets"] == []
    written = [p for p in Path(run["workdir"]).rglob("*") if p.is_file() and ".git" not in p.parts]
    assert any(p.name == "run.sh" for p in written)
    assert not [p for p in written if TOKEN in p.read_text(errors="replace")]


def test_a_stage_with_mcp_is_refused(cfg):
    cfg.tool = "copilot"
    cfg.mcp = McpConfig(servers={"docs": {"command": "docs-server"}})
    cfg.workflow.get("planned").mcp = ["docs"]
    e = make_engine(cfg, LocalRunner())
    t = planned(e)
    with pytest.raises(executors.McpUnsupportedError, match="MCP unsupported for tool copilot"):
        e.start_run(e.board.get(t.id), "programmer")
