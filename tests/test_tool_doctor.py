"""`koi doctor` per-tool checks (no real docker: patched, or absent from PATH)."""

from __future__ import annotations

import subprocess
from types import SimpleNamespace

import pytest

from koi import agent_images, doctor, tool_doctor
from koi.config import Config


@pytest.fixture
def cfg(repo, tmp_path, monkeypatch):
    for k in ("OPENAI_API_KEY", "CODEX_HOME"):
        monkeypatch.delenv(k, raising=False)
    d = tmp_path / "proj"
    d.mkdir()
    c = Config(name="p", repo=repo, dir=d)
    c.fallback_tool = "codex"
    return c


def fake_docker(run_code):
    """The image is there; `docker run` in it ends with `run_code`."""
    def run(cmd, timeout=20):
        return SimpleNamespace(returncode=run_code if cmd[:2] == ["docker", "run"] else 0, stdout="", stderr="")
    return run


@pytest.fixture
def image_without_codex(monkeypatch):
    monkeypatch.setattr(doctor, "_run", fake_docker(1))
    monkeypatch.setattr(agent_images, "image_label", lambda *a, **k: "claude")


def named(cfg, name):
    (c,) = [c for c in tool_doctor.check_tools(cfg) if c.name.startswith(name)]
    return c


def test_fallback_is_listed(cfg):
    assert tool_doctor.tools_in_use(cfg)["codex"] == ["fallback"]
    assert tool_doctor.tools_in_use is tool_doctor.tools_in_use and doctor.check_tools is tool_doctor.check_tools


def test_binary_missing_in_image_gives_build_command(cfg, image_without_codex):
    c = named(cfg, "codex binary")
    assert not c.ok and not c.required and "fallback" in c.detail
    assert "koi system image build --tools claude,codex" in c.fix


def test_login_from_api_key(cfg, image_without_codex, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "s3cr3t-value")
    c = named(cfg, "codex credential")
    assert c.ok and c.detail == "set (OPENAI_API_KEY)"
    assert "s3cr3t-value" not in "\n".join(x.line() for x in tool_doctor.check_tools(cfg))


def test_login_from_auth_file_or_missing(cfg, image_without_codex, monkeypatch, tmp_path):
    home = tmp_path / "home2"
    monkeypatch.setenv("HOME", str(home))
    c = named(cfg, "codex credential")
    assert not c.ok and not c.required and "fallback" in c.detail
    assert "codex login" in c.fix and "OPENAI_API_KEY" in c.fix
    (home / ".codex").mkdir(parents=True)
    (home / ".codex" / "auth.json").write_text("{}")
    c = named(cfg, "codex credential")
    assert c.ok and c.detail == "set (codex auth file)"


def names(cfg):
    return [c.name for c in tool_doctor.check_tools(cfg)]


def test_no_docker_or_image_leaves_the_binary_to_the_docker_check(cfg, monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))  # no docker binary: nothing is patched
    assert "codex binary `codex`" not in names(cfg) and "codex credential" in names(cfg)


def test_docker_timeout_still_reports(cfg, monkeypatch):
    def hang(cmd, *a, **k):
        raise subprocess.TimeoutExpired(cmd, k.get("timeout"))

    monkeypatch.setattr(subprocess, "run", hang)
    assert "codex binary `codex`" not in names(cfg) and "codex credential" in names(cfg)


def test_container_that_does_not_start_is_not_a_missing_binary(cfg, monkeypatch):
    cfg.tool = "codex"
    monkeypatch.setattr(doctor, "_run", fake_docker(125))
    c = named(cfg, "codex binary")
    assert not c.ok and not c.required and not c.need and "not checked" in c.detail


def test_the_projects_own_tool_is_required(cfg, image_without_codex, monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path / "home2"))
    cfg.tool, cfg.fallback_tool = "codex", ""
    for name in ("codex binary", "codex credential"):
        c = named(cfg, name)
        assert c.status == "fail" and c.tool == "codex" and "project" in c.detail


def test_claude_checks_only_where_claude_is_used(cfg):
    cfg.runner.kind = "local"
    cfg.tool, cfg.fallback_tool = "codex", ""
    assert doctor.check_runner(cfg) == [] and doctor.check_credentials(cfg) == []
    cfg.fallback_tool = "claude"
    assert [c.name for c in doctor.check_runner(cfg)] == ["claude CLI"] and doctor.check_credentials(cfg)
    cfg.fallback_tool = ""
    cfg.workflow.get("planned").tool = "claude"
    assert doctor.check_runner(cfg) and doctor.check_credentials(cfg)


@pytest.mark.parametrize("kind", ["docker", "local"])
def test_copilot_missing_cli_and_token(cfg, image_without_codex, monkeypatch, tmp_path, kind):
    monkeypatch.delenv("COPILOT_GITHUB_TOKEN", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    cfg.tool, cfg.fallback_tool, cfg.runner.kind = "copilot", "", kind
    cli, login, cap = (named(cfg, f"copilot {what}") for what in ("binary", "credential", "run cap"))
    assert cli.status == login.status == "fail"
    assert ("npm install -g @github/copilot" if kind == "local" else "--tools claude,copilot") in cli.fix
    assert "COPILOT_GITHUB_TOKEN=..." in login.fix and "Copilot Requests" in login.fix and "copilot login" not in login.fix
    assert not cap.required and "your plan" in cap.detail
    monkeypatch.setenv("COPILOT_GITHUB_TOKEN", "s3cr3t-value")
    assert named(cfg, "copilot credential").ok
    assert "s3cr3t-value" not in "\n".join(x.line() for x in tool_doctor.check_tools(cfg))
    cfg.tool_limits = {"copilot": {"runs_per_day": 5}}
    assert "copilot run cap" not in names(cfg)


@pytest.mark.parametrize("kind", ["docker", "local"])
def test_gemini_missing_cli_and_login(cfg, image_without_codex, monkeypatch, tmp_path, kind):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.setenv("HOME", str(tmp_path / "home2"))
    cfg.tool, cfg.fallback_tool, cfg.runner.kind = "gemini", "", kind
    cli, login = named(cfg, "gemini binary"), named(cfg, "gemini credential")
    assert cli.status == login.status == "fail"
    assert ("npm install -g @google/gemini-cli" if kind == "local" else "--tools claude,gemini") in cli.fix
    assert "GEMINI_API_KEY=..." in login.fix and "run `gemini` once" in login.fix and "gemini login" not in login.fix
    monkeypatch.setenv("GEMINI_API_KEY", "s3cr3t-value")
    assert named(cfg, "gemini credential").ok
    monkeypatch.delenv("GEMINI_API_KEY")
    (tmp_path / "home2" / ".gemini").mkdir(parents=True)
    (tmp_path / "home2" / ".gemini" / "oauth_creds.json").write_text("s3cr3t-value")
    login = named(cfg, "gemini credential")
    assert login.ok and login.detail == "set (gemini auth file)"
    assert "s3cr3t-value" not in "\n".join(x.line() for x in tool_doctor.check_tools(cfg))
