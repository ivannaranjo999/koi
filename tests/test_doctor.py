from __future__ import annotations

import datetime as dt
import subprocess
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from koi import doctor, paths, usage
from koi.cli import main


@pytest.fixture
def cfg(repo, tmp_path, monkeypatch):
    from koi.config import Config

    d = tmp_path / "proj"
    d.mkdir()
    for k in ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "TELEGRAM_BOT_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    return Config(name="p", repo=repo, dir=d)


def by_name(cfg, prefix):
    return [c for c in doctor.run_checks(cfg) if c.name.startswith(prefix)]


def fake_run(returncode=0):
    def run(cmd, **kw):
        return SimpleNamespace(returncode=returncode, stdout="", stderr="")
    return run


def test_repo_missing(cfg, tmp_path):
    cfg.repo = tmp_path / "nope"
    c = doctor.check_repo(cfg)
    assert len(c) == 1 and not c[0].ok


def test_not_git(cfg, tmp_path):
    cfg.repo = tmp_path
    assert not doctor.check_repo(cfg)[0].ok


def test_repo_ok_branch_and_remote(cfg):
    c = {x.name: x for x in doctor.check_repo(cfg)}
    assert c["repo"].ok and c["base branch"].ok
    assert not c["remote"].ok and not c["remote"].required
    cfg.git.release_branch = "nonexistent"
    assert not {x.name: x for x in doctor.check_repo(cfg)}["base branch"].ok
    cfg.git.release_branch = "main"
    subprocess.run(["git", "remote", "add", "origin", "/x"], cwd=cfg.repo, check=True)
    assert {x.name: x for x in doctor.check_repo(cfg)}["remote"].ok


def test_local_runner_claude(cfg, monkeypatch):
    cfg.runner.kind = "local"
    monkeypatch.setattr(doctor.shutil, "which", lambda n: None)
    assert not doctor.check_runner(cfg)[0].ok
    monkeypatch.setattr(doctor.shutil, "which", lambda n: "/usr/bin/claude")
    assert doctor.check_runner(cfg)[0].ok


def test_docker_unreachable_and_image(cfg, monkeypatch):
    monkeypatch.setattr(doctor.subprocess, "run", fake_run(1))
    c = doctor.check_runner(cfg)
    assert len(c) == 1 and not c[0].ok
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        return SimpleNamespace(returncode=1 if cmd[:3] == ["docker", "image", "inspect"] else 0, stdout="", stderr="")

    monkeypatch.setattr(doctor.subprocess, "run", run)
    c = doctor.check_runner(cfg)
    assert c[0].ok and not c[1].ok and "koi image build" in c[1].fix
    monkeypatch.setattr(doctor.subprocess, "run", fake_run(0))
    assert all(x.ok for x in doctor.check_runner(cfg) if x.required)


def test_docker_missing_binary(cfg, monkeypatch):
    def boom(*a, **k):
        raise FileNotFoundError("docker")
    monkeypatch.setattr(doctor.subprocess, "run", boom)
    assert not doctor.check_runner(cfg)[0].ok


def test_credentials(cfg, monkeypatch):
    assert not doctor.check_credentials(cfg)[0].ok
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sekret")
    assert doctor.check_credentials(cfg)[0].ok
    cfg.billing.mode = "api"
    assert not doctor.check_credentials(cfg)[0].ok
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sekret2")
    assert doctor.check_credentials(cfg)[0].ok
    cfg.billing.mode = "subscription"
    cfg.runner.kind = "local"
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN")
    assert not doctor.check_credentials(cfg)[0].ok  # local runner needs the token too
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sekret")
    assert doctor.check_credentials(cfg)[0].ok


def test_claude_version_shown(cfg, monkeypatch):
    out = SimpleNamespace(returncode=0, stdout="2.1.337 (Claude Code)\n", stderr="")
    monkeypatch.setattr(doctor, "_run", lambda cmd, timeout=20: out)
    monkeypatch.setattr(doctor.shutil, "which", lambda n: "/usr/bin/claude")
    cfg.runner.kind = "local"
    assert "2.1.337" in doctor.check_runner(cfg)[0].detail
    cfg.runner.kind = "docker"
    c = {x.name: x for x in doctor.check_runner(cfg)}
    assert "2.1.337" in c["claude version"].detail


def test_env_perms(cfg):
    assert doctor.check_env_perms(cfg)[0].ok
    for env in (paths.secrets_env(), cfg.env_path):
        env.parent.mkdir(parents=True, exist_ok=True)
        env.write_text("X=1\n")
        env.chmod(0o644)
        bad = [c for c in doctor.check_env_perms(cfg) if not c.ok]
        assert len(bad) == 1 and env.name in bad[0].name and f"chmod 600 {env}" in bad[0].fix
        env.chmod(0o600)
        assert all(c.ok for c in doctor.check_env_perms(cfg))
    assert len(doctor.check_env_perms(cfg)) == 2


def test_usage(cfg, monkeypatch):
    monkeypatch.setattr(usage, "fetch", lambda *a, **k: None)
    assert not doctor.check_usage(cfg)[0].ok
    u = usage.parse("subscription\nCurrent session: 63% used · resets Dec 8, 3:10pm (Europe/Madrid)",
                    now=dt.datetime(2026, 12, 8, 12, 0, tzinfo=ZoneInfo("Europe/Madrid")))
    monkeypatch.setattr(usage, "fetch", lambda *a, **k: u)
    c = doctor.check_usage(cfg)[0]
    assert c.ok and "63%" in c.detail
    cfg.billing.mode = "api"
    assert doctor.check_usage(cfg) == []


def test_telegram(cfg, monkeypatch):
    c = doctor.check_telegram(cfg)[0]
    assert not c.ok and not c.required
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "tok")
    cfg.telegram.chat_ids = [1]
    assert doctor.check_telegram(cfg)[0].ok


def test_exit_code_and_no_secrets(cfg, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "SECRET-OAUTH")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "SECRET-TG")
    cfg.runner.kind = "local"
    monkeypatch.setattr(doctor.shutil, "which", lambda n: "/bin/claude")
    u = usage.parse("subscription\nCurrent session: 10% used")
    monkeypatch.setattr(usage, "fetch", lambda *a, **k: u)
    text, code = doctor.doctor(cfg)
    assert code == 0 and "SECRET" not in text
    cfg.repo = cfg.repo / "missing"
    text, code = doctor.doctor(cfg)
    assert code == 1 and "SECRET" not in text and "✗" in text


def test_cli_doctor(cfg, monkeypatch, capsys):
    monkeypatch.setattr("koi.cli._cfg", lambda args: cfg)
    cfg.runner.kind = "local"
    monkeypatch.setattr(doctor.shutil, "which", lambda n: None)
    monkeypatch.setattr(usage, "fetch", lambda *a, **k: None)
    assert main(["doctor"]) == 1
    assert "koi doctor" in capsys.readouterr().out


def test_ticket_files_check(cfg):
    from koi.board import Board
    assert doctor.check_tickets(cfg) == []
    b = Board(cfg.board_dir)
    b.create("fine")
    assert doctor.check_tickets(cfg)[0].ok
    (cfg.board_dir / "T-009-bad.md").write_text("---\nid: T-009\ntitle: a: b\n---\n")
    [c] = doctor.check_tickets(cfg)
    assert not c.ok and c.required and "T-009-bad.md, line 3" in c.detail


def test_redundant_routing_override_is_informational(cfg):
    cfg.config_path.parent.mkdir(parents=True, exist_ok=True)
    text = "models:\n  routing:\n    programmer: {large: medium, small: medium}\n"
    cfg.config_path.write_text(text)
    out = doctor.check_routing(cfg)
    assert len(out) == 1 and not out[0].required and "programmer.large" in out[0].detail
    assert "programmer.small" not in out[0].detail


def test_check_tools_names_stage_and_never_prints_secret(cfg, monkeypatch, fake_tool):
    from koi import executors
    fake_tool.needs = executors.Needs(binary="nonexistent-bin-xyz", env=("FAKE_KEY",), billing="api")
    monkeypatch.setenv("FAKE_KEY", "s3cr3t-value")
    cfg.runner.kind = "local"
    cfg.workflow.get("planned").tool = "fake"
    checks = doctor.check_tools(cfg)
    text = "\n".join(c.line() for c in checks)
    assert "s3cr3t-value" not in text
    assert "stage planned" in text and "FAKE_KEY" in text and "billing api" in text
    assert any("binary" in c.name and not c.ok and not c.required for c in checks)
    assert any("FAKE_KEY" in c.name and c.ok for c in checks)
    monkeypatch.delenv("FAKE_KEY")
    assert any("FAKE_KEY" in c.name and not c.ok for c in doctor.check_tools(cfg))


def test_check_tools_claude_only_adds_nothing(cfg):
    assert doctor.check_tools(cfg) == []
