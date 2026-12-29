"""`koi doctor` and NEXT STEPS name only the AI tools a project uses (T-501). No real docker, CLI or server."""

from __future__ import annotations

import shutil
from types import SimpleNamespace

import pytest

from koi import agent_images, doctor, local_probe, runner_health, tool_versions, wizard
from koi.config import Config

SECRET = "s3cr3t-value"


@pytest.fixture
def cfg(repo, tmp_path, monkeypatch):
    for k in ("OPENAI_API_KEY", "CODEX_HOME", "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "empty-home"))
    monkeypatch.setattr(shutil, "which", lambda n, *a, **k: None)
    monkeypatch.setattr(doctor.usage, "fetch_raw", lambda: None)
    monkeypatch.setattr(tool_versions, "newest", lambda tool: None)
    monkeypatch.setattr(runner_health, "probe", lambda image: (True, ""))
    d = tmp_path / "proj"
    d.mkdir()
    c = Config(name="p", repo=repo, dir=d)
    c.tool = "codex"
    c.runner.kind = "local"
    return c


def docker_with(monkeypatch, tools, image=True):
    """A Docker whose agent image has the CLIs `tools`."""
    def run(cmd, timeout=20):
        code = 0
        if cmd[:2] == ["docker", "run"] and "command -v" in cmd[-1]:
            code = 0 if cmd[-1].split()[-1] in tools else 127
        elif cmd[:3] == ["docker", "image", "inspect"]:
            code = 0 if image else 1
        return SimpleNamespace(returncode=code, stdout="1.0\n", stderr="")

    monkeypatch.setattr(doctor, "_run", run)
    monkeypatch.setattr(agent_images, "image_label", lambda *a, **k: ",".join(tools))


def steps(cfg):
    return "\n".join(wizard.next_steps(cfg, doctor.run_checks(cfg), False))


def everything(cfg):
    return doctor.doctor(cfg, show_all=True)[0] + "\n" + steps(cfg)


def test_codex_local_runner_never_names_claude(cfg):
    text = everything(cfg)
    assert "claude" not in text.lower()
    assert "Install `codex` (`npm install -g @openai/codex`)" in text
    assert "`codex login`" in steps(cfg) and "OPENAI_API_KEY" in steps(cfg)


@pytest.mark.parametrize("image", [True, False])
def test_codex_docker_runner_never_names_claude(cfg, monkeypatch, image):
    cfg.runner.kind = "docker"
    docker_with(monkeypatch, ["codex"], image)
    text = everything(cfg)
    assert "claude" not in text.lower() and "`codex login`" in text
    assert ("Build the agent image" in text) is not image
    assert ("codex binary" in text) is image  # without an image, "agent image" is the one failed check


def test_image_without_the_tool_gives_the_build_command(cfg, monkeypatch):
    cfg.runner.kind = "docker"
    docker_with(monkeypatch, ["claude"])
    assert "Add `codex` to the agent image: `koi system image build --tools claude,codex`" in steps(cfg)


@pytest.mark.parametrize("how", ["key", "file"])
def test_codex_with_either_login_has_no_login_step(cfg, monkeypatch, tmp_path, how):
    if how == "key":
        monkeypatch.setenv("OPENAI_API_KEY", SECRET)
    else:
        (tmp_path / "empty-home" / ".codex").mkdir(parents=True)
        (tmp_path / "empty-home" / ".codex" / "auth.json").write_text(SECRET)
    (c,) = [c for c in doctor.run_checks(cfg) if c.name == "codex credential"]
    text = everything(cfg)
    assert c.ok and "codex login" not in text and SECRET not in text


@pytest.mark.parametrize("where", ["fallback", "stage"])
def test_codex_with_claude_elsewhere_checks_both(cfg, where):
    if where == "fallback":
        cfg.fallback_tool = "claude"
    else:
        cfg.workflow.get("planned").tool = "claude"
    text = steps(cfg)
    assert "`claude setup-token`" in text and "`codex login`" in text and "Install Claude Code" in text


def test_tool_of_a_stage_only_is_a_warning_with_a_step(cfg):
    cfg.tool = "claude"
    cfg.workflow.get("planned").tool = "codex"
    (c,) = [c for c in doctor.run_checks(cfg) if c.name == "codex credential"]
    assert c.status == "warn" and "`codex login`" in steps(cfg)


def test_claude_project_steps_are_unchanged(cfg):
    cfg.tool = "claude"
    text = steps(cfg)
    assert "Install Claude Code (https://claude.com/claude-code) so `claude` is on PATH" in text
    assert "Run `claude setup-token`, then paste it after CLAUDE_CODE_OAUTH_TOKEN= in " in text
    assert "Log in to Claude with your subscription: `claude /login`" in text and "codex" not in text


def local_ai(cfg, monkeypatch, answer):
    calls = []

    def models(url, key=None):
        calls.append(url)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(local_probe, "list_models", models)
    cfg.tool, cfg.local.model = "local-ai", "qwen:14b"
    return calls


def test_local_ai_server_down_names_server_and_model(cfg, monkeypatch):
    calls = local_ai(cfg, monkeypatch, local_probe.ProbeError("Connection refused"))
    text = steps(cfg)
    assert len(calls) == 1  # the doctor's probe is reused
    assert cfg.local.base_url in text and "qwen:14b" in text and "koi config set local.model" in text
    assert not any(w in text.lower() for w in ("claude", "token", "api_key", "codex login"))


def test_local_ai_missing_model_or_key(cfg, monkeypatch):
    local_ai(cfg, monkeypatch, ["other"])
    assert "Get the model with `ollama pull qwen:14b`" in steps(cfg)
    local_ai(cfg, monkeypatch, local_probe.ProbeError("HTTP 401", 401))
    text = steps(cfg)
    assert "Set the server's key: KOI_LOCAL_API_KEY=" in text and "Start your model server" not in text


def test_shared_cli_is_one_step(cfg, monkeypatch):
    local_ai(cfg, monkeypatch, ["qwen:14b"])
    cfg.fallback_tool = "codex"
    assert steps(cfg).count("Install `codex`") == 1
