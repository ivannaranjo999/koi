from __future__ import annotations

import datetime as dt
import os
import subprocess
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from koi import config, doctor, paths, usage
from koi.cli import main


@pytest.fixture
def cfg(repo, tmp_path, monkeypatch):
    from koi.config import Config

    d = tmp_path / "proj"
    d.mkdir()
    for k in ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    return Config(name="p", repo=repo, dir=d)


def by_name(cfg, prefix):
    return [c for c in doctor.run_checks(cfg) if c.name.startswith(prefix)]


def fake_run(returncode=0):
    def run(cmd, *a, **kw):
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

    def run(cmd, *a, **kw):
        calls.append(cmd)
        return SimpleNamespace(returncode=1 if cmd[:3] == ["docker", "image", "inspect"] else 0, stdout="", stderr="")

    monkeypatch.setattr(doctor.subprocess, "run", run)
    c = doctor.check_runner(cfg)
    assert c[0].ok and not c[1].ok and "koi system image build" in c[1].fix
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


USAGE_FIX = __import__("pathlib").Path(__file__).parent / "fixtures" / "usage"


def test_usage(cfg, monkeypatch):
    monkeypatch.setattr(usage, "fetch_raw", lambda *a, **k: None)
    assert not doctor.check_usage(cfg)[0].ok
    text = "subscription\nCurrent session: 63% used · resets Dec 8, 3:10pm (Europe/Madrid)"
    monkeypatch.setattr(usage, "fetch_raw", lambda *a, **k: text)
    c = doctor.check_usage(cfg)[0]
    assert c.ok and "63%" in c.detail
    cfg.billing.mode = "api"
    assert doctor.check_usage(cfg) == []


def test_usage_is_read_only_for_a_project_that_can_run_claude(cfg, monkeypatch):
    reads = []
    monkeypatch.setattr(usage, "fetch_raw", lambda *a, **k: reads.append(1) or (USAGE_FIX / "new.txt").read_text())
    assert cfg.billing.mode == "subscription"
    cfg.tool = "codex"
    assert doctor.check_usage(cfg) == [] and reads == []
    cfg.fallback_tool = "claude"  # claude may still run here, so its usage matters
    assert doctor.check_usage(cfg)[0].ok and reads == [1]
    cfg.tool, cfg.fallback_tool = "claude", ""
    assert doctor.check_usage(cfg)[0].ok and reads == [1, 1]


def test_usage_cli_failure_is_blocking(cfg, monkeypatch):
    monkeypatch.setattr(usage, "fetch_raw", lambda *a, **k: None)
    [c] = doctor.check_usage(cfg)
    assert c.name == "subscription usage" and not c.ok and c.required


def test_usage_format_not_understood(cfg, monkeypatch):
    monkeypatch.setattr(usage, "fetch_raw", lambda *a, **k: (USAGE_FIX / "garbage.txt").read_text())
    [c] = doctor.check_usage(cfg)
    assert c.name == "subscription usage format" and not c.ok and not c.required
    assert "usage format not understood" in c.detail and "koi usage --full" in c.fix


def test_usage_reset_unknown_names_the_window(cfg, monkeypatch):
    monkeypatch.setattr(usage, "fetch_raw", lambda *a, **k: (USAGE_FIX / "no_reset.txt").read_text())
    [c] = doctor.check_usage(cfg)
    assert c.name == "subscription usage reset" and not c.ok and not c.required
    assert "reset time unknown for session, week" in c.detail
    assert "safe lane" in c.detail


def test_usage_ok_with_fixtures(cfg, monkeypatch):
    monkeypatch.setattr(usage, "fetch_raw", lambda *a, **k: (USAGE_FIX / "new.txt").read_text())
    [c] = doctor.check_usage(cfg)
    assert c.name == "subscription usage" and c.ok and "session 72%" in c.detail


def test_old_telegram_section_is_loaded_and_named_once(cfg):
    assert doctor.check_old_settings(cfg) == []
    path = paths.project_config(cfg.name)
    path.write_text(path.read_text() + "telegram:\n  chat_ids: [1]\n")
    [c] = doctor.check_old_settings(config.load(cfg.name))
    assert c.ok and not c.required and "telegram" in c.detail and str(path) in c.detail


def test_exit_code_and_no_secrets(cfg, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "SECRET-OAUTH")
    monkeypatch.setenv("GITHUB_TOKEN", "SECRET-GH")
    cfg.runner.kind = "local"
    monkeypatch.setattr(doctor.shutil, "which", lambda n: "/bin/claude")
    monkeypatch.setattr(usage, "fetch_raw", lambda *a, **k: "subscription\nCurrent session: 30% used")
    text, code = doctor.doctor(cfg)
    assert code == 0 and "SECRET" not in text and "reset time unknown" in text
    cfg.repo = cfg.repo / "missing"
    text, code = doctor.doctor(cfg)
    assert code == 1 and "SECRET" not in text and text.startswith("x fail  ")


def test_cli_doctor(cfg, monkeypatch, capsys):
    monkeypatch.setattr("koi.cli._cfg", lambda args: cfg)
    cfg.runner.kind = "local"
    monkeypatch.setattr(doctor.shutil, "which", lambda n: None)
    monkeypatch.setattr(usage, "fetch_raw", lambda *a, **k: None)
    assert main(["doctor"]) == 1
    out = capsys.readouterr().out
    assert out.startswith("x fail  ") and "failed" in out and "fix: " in out


def test_ticket_files_check(cfg):
    from koi.board import Board
    assert doctor.check_tickets(cfg) == []
    b = Board(cfg.board_dir)
    b.create("fine")
    assert doctor.check_tickets(cfg)[0].ok
    (cfg.board_dir / "T-009-bad.md").write_text("---\nid: T-009\ntitle: [a\n---\n")
    [c] = doctor.check_tickets(cfg)
    assert not c.ok and c.required and "T-009-bad.md, line 3" in c.detail


def test_redundant_routing_override_is_informational(cfg):
    cfg.config_path.parent.mkdir(parents=True, exist_ok=True)
    text = "models:\n  routing:\n    reviewer: {large: medium, small: medium}\n    uiux: {large: medium}\n"
    cfg.config_path.write_text(text)
    out = doctor.check_routing(cfg)
    assert len(out) == 1 and not out[0].required and "uiux.large" in out[0].detail
    assert "reviewer" not in out[0].detail  # reviewer.large: medium turns the quality bias off for that cell
    cfg.models.quality_bias = "cost"
    assert "reviewer.large" in (detail := doctor.check_routing(cfg)[0].detail) and "reviewer.small" not in detail


def _mcp_cfg(cfg, servers, kind="docker"):
    from koi import mcp as mcp_mod
    cfg.runner.kind = kind
    cfg.mcp.servers = servers
    first = cfg.workflow.stages[0]
    first.mcp = list(servers)
    return cfg


def test_mcp_no_servers_no_checks(cfg, monkeypatch):
    monkeypatch.setattr(doctor, "_run", lambda *a, **k: pytest.fail("no subprocess expected"))
    assert doctor.check_mcp(cfg) == []


def test_runner_image_validated(tmp_path):
    from test_config import _load_yaml
    assert _load_yaml(tmp_path, "runner:\n  image: my/koi-agent:1\n").runner.image == "my/koi-agent:1"
    for bad in ('""', '"a b"'):
        with pytest.raises(ValueError, match="runner.image must be"):
            _load_yaml(tmp_path, f"runner:\n  image: {bad}\n")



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


def test_sweep_sources(cfg):
    import yaml
    (c,) = by_name(cfg, "sweep.enabled")
    assert c.ok and not c.required and "true" in c.detail and "built-in default" in c.detail
    paths.global_config().parent.mkdir(parents=True, exist_ok=True)
    paths.global_config().write_text("defaults:\n  sweep:\n    enabled: false\n")
    (s,) = by_name(cfg, "sweep.enabled")
    assert "machine-wide defaults" in s.detail
    paths.project_config("p").parent.mkdir(parents=True, exist_ok=True)
    paths.project_config("p").write_text(yaml.safe_dump({"sweep": {"enabled": True}}))
    (s,) = by_name(cfg, "sweep.enabled")
    assert "project koi.yaml" in s.detail


def test_check_routines_silent_and_warns(cfg, monkeypatch):
    from koi import digest

    monkeypatch.setattr(digest, "attention_routines", lambda *a, **k: [])
    assert doctor.check_routines(cfg) == []
    rows = [{"name": "sweep", "chip": "overdue"}, {"name": "x", "chip": "failing"}, {"name": "dig", "chip": "never ran"}]
    monkeypatch.setattr(digest, "attention_routines", lambda *a, **k: rows)
    c = doctor.check_routines(cfg)
    assert len(c) == 1 and not c[0].ok and not c[0].required
    assert "sweep (overdue)" in c[0].detail and "dig (never ran)" in c[0].detail and "failing" not in c[0].detail


def test_container_start_and_kernel_modules(cfg, monkeypatch):
    from koi import runner_health
    monkeypatch.setattr(doctor.subprocess, "run", fake_run(0))
    monkeypatch.setattr(runner_health, "probe", lambda image, **kw: (False, "failed to set up container networking: veth"))
    monkeypatch.setattr(runner_health, "kernel_mismatch", lambda *a, **k: "running kernel 7.3.8 has no modules: reboot")
    monkeypatch.setattr(doctor.sys, "platform", "linux")
    c = {x.name: x for x in doctor.check_runner(cfg)}
    assert not c["container start"].ok and c["container start"].required
    assert "reboot" in c["container start"].fix
    assert not c["kernel modules"].ok and not c["kernel modules"].required
    monkeypatch.setattr(runner_health, "probe", lambda image, **kw: (True, "ok"))
    monkeypatch.setattr(runner_health, "kernel_mismatch", lambda *a, **k: None)
    c = {x.name: x for x in doctor.check_runner(cfg)}
    assert c["container start"].ok and c["kernel modules"].ok


class _FakeRunner:
    def __init__(self, text, code=0):
        self.text, self.code, self.cmds = text, code, []

    def run_command(self, repo, command, timeout_s, name=None, cpus=None):
        self.cmds.append(command)
        return self.code, self.text


def test_ci_runtimes_are_checked_in_the_agent_image(cfg):
    """T-395: with the docker runner koi system ci-check runs in the agent image, so the host's pythons do not matter."""
    ok = doctor._ci_runtimes_in_image(cfg, "python", ["3.11", "3.13"], _FakeRunner("have:python3.11\nhave:uv\n"))
    assert ok[0].ok and "3.13 via uv in the agent image" in ok[0].detail
    both = doctor._ci_runtimes_in_image(cfg, "python", ["3.11"], _FakeRunner("have:python3.11\n"))
    assert both[0].ok and both[0].detail == "in the agent image"
    bad = doctor._ci_runtimes_in_image(cfg, "python", ["3.11", "3.13"], _FakeRunner("have:python3.11\n"))
    assert not bad[0].ok and "3.13" in bad[0].detail and not bad[0].required
    assert doctor._ci_runtimes_in_image(cfg, "python", ["3.13"], _FakeRunner("", code=125)) == []


_LONG = "run `docker run --rm --entrypoint true registry.example.invalid/koi/agent:latest` and read /very/long/path/to.log"


def _checks(*more):
    return [doctor.Check("repo", True, "/r"), doctor.Check("remote", True, "origin"), *more]


@pytest.mark.parametrize("columns", [80, 120])
def test_table_puts_problems_first_with_whole_fixes(monkeypatch, columns):
    from koi import textfmt
    monkeypatch.setattr(textfmt, "width", lambda: columns)
    fine = doctor.table(_checks())
    assert fine == "+ ok    2 ok: repo, remote (koi doctor -a lists them)"
    warn = doctor.Check("dashboard", False, "half configured", "set dashboard_port", required=False)
    only = doctor.table(_checks(warn)).splitlines()
    assert only[0].split()[:3] == ["!", "warn", "dashboard"] and only[1].strip() == "fix: set dashboard_port"
    failed = doctor.table(_checks(warn, doctor.Check("docker", False, "not reachable", _LONG))).splitlines()
    assert failed[0].split()[:3] == ["x", "fail", "docker"] and failed[1].strip() == f"fix: {_LONG}"
    assert [ln.split()[2] for ln in failed if ln[:1] in "x!"] == ["docker", "dashboard"]
    assert failed[-1].startswith("+ ok    2 ok")
    everything = doctor.table(_checks(warn), show_all=True)
    assert "+ ok    repo" in everything and "+ ok    remote" in everything and "lists them" not in everything


def test_table_of_unknown_items(cfg, monkeypatch):
    from koi import home_layout
    monkeypatch.setattr(home_layout, "unknown_leftovers", lambda: [("demo", "move it")])
    out = doctor.table(doctor.check_layout(None))
    assert out.startswith("! warn  unknown ~/.koi items") and "demo" in out and "fix: demo: move it" in out


def test_cli_doctor_all(cfg, monkeypatch, capsys):
    monkeypatch.setattr("koi.cli._cfg", lambda args: cfg)
    monkeypatch.setattr(doctor, "run_checks", lambda c: _checks())
    for flag in ("-a", "--all"):
        assert main(["doctor", flag]) == 0
        assert "+ ok    repo" in capsys.readouterr().out


def test_a_token_left_in_an_env_file_reaches_nobody(cfg, monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    paths.ensure_secret_file(paths.secrets_env(), "TELEGRAM_BOT_TOKEN=123:abc\n")
    config.load(cfg.name)
    assert "TELEGRAM_BOT_TOKEN" not in os.environ
