"""Stages run for real on `tool: gemini` and `fallback_tool: gemini`: LocalRunner and a fake `gemini`, no account."""

import json
import os
from pathlib import Path

import pytest

from koi import config as config_mod, executors, feed, paths
from koi.config import McpConfig
from koi.runners.local import LocalRunner

from codex_e2e_helpers import codex_engine as make_engine, planned, run_stage
from engine_helpers import FixedBudget

FAKE_DIR = Path(__file__).resolve().parent / "fixtures" / "fake_gemini"
KEY = "gemini-key-VALUE"
LOGIN = "refresh-token-VALUE"
HOST = ("GOOGLE_API_KEY", "GOOGLE_GENAI_USE_VERTEXAI", "GOOGLE_GENAI_USE_GCA", "GEMINI_CLI_HOME", "GEMINI_SYSTEM_MD")


@pytest.fixture(autouse=True)
def fake_gemini(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", f"{FAKE_DIR}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("HOME", str(tmp_path / "person"))
    monkeypatch.setenv("GEMINI_API_KEY", KEY)


def login_file():
    path = Path(os.environ["HOME"]) / ".gemini" / "oauth_creds.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"refresh_token": LOGIN}))
    (path.parent / "settings.json").write_text("{}")
    return path


def seen(run):
    return json.loads((Path(run["workdir"]) / "out" / "fake-gemini.json").read_text())


def assert_good(run):
    assert (run["tool"], run["status"], run["outcome"]) == ("gemini", "finished", "success")
    assert (run["num_turns"], run["cost_usd"], run["session_id"]) == (1, 0, "fake-session")
    assert (run["input_tokens"], run["output_tokens"], run["cache_read_tokens"]) == (100, 20, 60)


def assert_not_written(run, *values):
    """No file of the run folder has a secret."""
    written = [p for p in Path(run["workdir"]).rglob("*") if p.is_file() and not p.is_symlink() and ".git" not in p.parts]
    assert any(p.name == "run.sh" for p in written)
    assert not [p for p in written if any(v in p.read_text(errors="replace") for v in values)]


def test_project_tool_runs_a_stage(cfg):
    cfg.tool = "gemini"
    cfg.models.tools = {"gemini": dict.fromkeys(("small", "medium", "large"), "gemini-pro")}
    e = make_engine(cfg, LocalRunner())
    t = planned(e)
    run = run_stage(e, t.id)
    assert_good(run)
    got = seen(run)
    assert got["model"] == "gemini-pro" and got["cwd"] == str(Path(run["workdir"]) / "repo")
    assert e.board.get(t.id).status not in ("planned", "needs_human")
    items = feed.read(Path(run["workdir"]) / "out" / "stream.jsonl", False).items
    assert [i.text for i in items] == ["done", "Finished"]


def test_stage_tool_and_claude_tier_names(cfg):
    cfg.workflow.get("planned").tool = "gemini"
    e = make_engine(cfg, LocalRunner())
    run = run_stage(e, planned(e).id)
    assert_good(run)
    assert "--model" not in seen(run)["argv"] and run["model"] == "gemini default"


def test_fallback_runs_while_the_gate_is_closed(cfg):
    cfg.fallback_tool, cfg.fallback_stages = "gemini", ["planned"]
    e = make_engine(cfg, LocalRunner(), FixedBudget(0))
    run = run_stage(e, planned(e).id)
    assert_good(run)
    assert run["fallback"] == 1


@pytest.mark.parametrize("how", ["FAIL", "CUT"])
def test_a_failed_or_cut_off_run_is_a_failure(cfg, monkeypatch, how):
    monkeypatch.setenv(f"FAKE_GEMINI_{how}", "1")
    cfg.tool = "gemini"
    e = make_engine(cfg, LocalRunner())
    run = run_stage(e, planned(e).id)
    assert run["status"] == "failed"


@pytest.mark.parametrize("key, file, env", [
    (True, False, ["GEMINI_API_KEY"]), (False, True, ["GOOGLE_GENAI_USE_GCA"]), (True, True, ["GEMINI_API_KEY"])])
def test_a_run_gets_its_own_login_only(cfg, monkeypatch, tmp_path, key, file, env):
    monkeypatch.delenv("GEMINI_API_KEY")
    monkeypatch.setenv("KOI_HOME", str(tmp_path / "koi-home"))
    env_file = paths.project_env("test")
    env_file.parent.mkdir(parents=True)
    env_file.write_text("OPENAI_API_KEY=sk\nCLAUDE_CODE_OAUTH_TOKEN=c\nGITHUB_TOKEN=g\nCOPILOT_GITHUB_TOKEN=p\n"
                        + (f"GEMINI_API_KEY={KEY}\n" if key else ""))
    cfg.secrets = config_mod.load_secrets("test")
    for name in ("GITHUB_TOKEN", *HOST):  # the person's own shell
        monkeypatch.setenv(name, "host")
    host = login_file() if file else None
    cfg.tool = "gemini"
    e = make_engine(cfg, LocalRunner())
    run = run_stage(e, planned(e).id)
    assert_good(run)
    got = seen(run)
    assert (got["env"], got["claude_secrets"]) == (env, [])
    assert got["login_file"] == (str(host.resolve()) if file else None)  # a link, no copy
    assert got["gemini_home"] == (["oauth_creds.json"] if file else [])  # not the person's settings.json
    assert_not_written(run, KEY, LOGIN)


def test_a_run_without_any_login_fails(cfg, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY")
    cfg.tool = "gemini"
    e = make_engine(cfg, LocalRunner())
    assert run_stage(e, planned(e).id)["status"] == "failed"


def test_a_stage_with_mcp_is_refused(cfg):
    cfg.tool = "gemini"
    cfg.mcp = McpConfig(servers={"docs": {"command": "docs-server"}})
    cfg.workflow.get("planned").mcp = ["docs"]
    e = make_engine(cfg, LocalRunner())
    t = planned(e)
    with pytest.raises(executors.McpUnsupportedError, match="MCP unsupported for tool gemini"):
        e.start_run(e.board.get(t.id), "programmer")
