"""`koi mcp` (T-192): registry editing, secrets, approval gate. Nothing real runs (the health probe is stubbed)."""
import os
import stat

import pytest
import yaml

from koi import cli, config as config_mod, paths, projects


@pytest.fixture
def proj(repo, monkeypatch):
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    from koi import mcp_probe

    monkeypatch.setattr(mcp_probe, "probe", lambda *a, **k: mcp_probe.ProbeResult(
        server=a[0].name, status="ok", checked_at="2026-01-01T00:00:00+00:00"))
    pdir = projects.init_project(repo, "demo")
    monkeypatch.chdir(repo)
    return pdir.name


def run(*argv):
    try:
        return cli.main(["mcp", *argv])
    except SystemExit as e:  # koi exits through SystemExit for refusals
        return e.code


def shown(*argv):
    return cli.main(["get", "mcp", *argv])


def machine():
    d = yaml.safe_load(paths.global_config().read_text()) or {}
    return d.get("defaults", {}).get("mcp", {}).get("servers", {})


def project():
    return yaml.safe_load(paths.project_config("demo").read_text()).get("mcp", {}).get("servers", {})


def test_add_list_machine_wide(proj, capsys):
    assert run("add", "fs", "--command", "npx", "--arg=-y", "--arg", "srv", "--description", "files") == 0
    assert machine()["fs"] == {"command": "npx", "args": ["-y", "srv"], "description": "files"}
    capsys.readouterr()
    assert shown() == 0
    out = capsys.readouterr().out
    assert "fs" in out and "machine-wide" in out and "enabled" in out


def test_project_scope_and_edit_disable_remove(proj, capsys):
    assert run("add", "web", "--url", "https://x.example/mcp", "-p", "demo") == 0
    assert project()["web"]["transport"] == "http"
    assert run("edit", "web", "--url", "https://y.example/mcp", "-p", "demo") == 0
    assert project()["web"]["url"] == "https://y.example/mcp"
    assert run("disable", "web", "-p", "demo") == 0
    assert project()["web"]["enabled"] is False
    assert run("enable", "web", "-p", "demo") == 0
    assert project()["web"]["enabled"] is True
    assert run("remove", "web", "-p", "demo") == 0
    assert "web" not in project()
    config_mod.load("demo")  # still loads


def test_comments_survive(proj):
    p = paths.project_config("demo")
    p.write_text("# keep me\n" + p.read_text())
    run("add", "fs", "--command", "x", "-p", "demo")
    assert p.read_text().startswith("# keep me")


def test_duplicate_and_invalid_rejected(proj, capsys):
    run("add", "fs", "--command", "x")
    assert run("add", "fs", "--command", "y") == 1
    assert run("add", "BAD NAME", "--command", "y") == 1
    assert run("add", "ghp", "--command", "y", "--secret-env", "GITHUB_TOKEN") == 1
    assert "ghp" not in machine()


def test_non_tty_missing_args(proj, capsys):
    assert run("add") == 1
    assert "missing NAME" in capsys.readouterr().err
    assert run("add", "x") == 1
    assert "--command" in capsys.readouterr().err
    assert run("assign", "-p", "demo") == 1
    assert "missing STAGE" in capsys.readouterr().err


def test_secret_from_env_machine_and_project(proj, monkeypatch, capsys):
    monkeypatch.setenv("MY_SRC", "s3cr3t-value")
    assert run("add", "api", "--url", "https://a.example/mcp", "--secret-header", "Authorization=API_TOKEN",
               "--secret-from-env", "MY_SRC") == 0
    f = paths.secrets_env()
    assert "API_TOKEN=s3cr3t-value" in f.read_text()
    assert stat.S_IMODE(f.stat().st_mode) == 0o600
    assert machine()["api"]["secret_headers"] == {"Authorization": "API_TOKEN"}
    assert "s3cr3t-value" not in paths.global_config().read_text()
    assert run("add", "pr", "--command", "x", "--secret-env", "PR_KEY", "--secret-from-env", "MY_SRC", "-p", "demo") == 0
    assert "PR_KEY=s3cr3t-value" in paths.project_env("demo").read_text()
    assert stat.S_IMODE(paths.project_env("demo").stat().st_mode) == 0o600
    capsys.readouterr()
    shown("-p", "demo")
    out = capsys.readouterr().out
    assert "s3cr3t-value" not in out and "API_TOKEN: set" in out and "PR_KEY: set" in out


def test_secret_missing_shown_missing(proj, capsys):
    run("add", "api", "--command", "x", "--secret-env", "NOPE_KEY")
    capsys.readouterr()
    shown()
    assert "NOPE_KEY: missing" in capsys.readouterr().out


def test_secret_from_env_unset_var(proj, capsys):
    assert run("add", "api", "--command", "x", "--secret-env", "K1", "--secret-from-env", "NO_SUCH_VAR_X") == 1
    assert "NO_SUCH_VAR_X" in capsys.readouterr().err


def test_assign_validates_and_replaces(proj, capsys):
    run("add", "a", "--command", "x")
    run("add", "b", "--command", "y", "-p", "demo")
    assert run("assign", "nope", "a", "-p", "demo") == 1
    assert run("assign", "in_progress", "zzz", "-p", "demo") == 1
    assert run("assign", "in_progress", "a", "b", "-p", "demo") == 0
    wf = yaml.safe_load(paths.project_config("demo").read_text())["workflow"]
    st = {s["id"]: s for s in wf}
    assert st["in_progress"]["mcp"] == ["a", "b"]
    cfg = config_mod.load("demo")
    assert cfg.workflow.get("in_progress").mcp == ["a", "b"]
    assert run("assign", "in_progress", "b", "-p", "demo") == 0
    assert config_mod.load("demo").workflow.get("in_progress").mcp == ["b"]
    assert run("assign", "in_progress", "-p", "demo") == 0
    assert config_mod.load("demo").workflow.get("in_progress").mcp == []


def test_remove_refused_while_assigned(proj, capsys):
    run("add", "a", "--command", "x", "-p", "demo")
    run("assign", "in_progress", "a", "-p", "demo")
    assert run("remove", "a", "-p", "demo") == 1
    assert "in_progress" in capsys.readouterr().err
    assert "a" in project()


def test_approval_gate(proj, monkeypatch, capsys):
    run("add", "dangerous", "--command", "x", "--writes-outside-repo")
    # non-TTY without --approve: refused, nothing changed
    assert run("assign", "in_progress", "dangerous", "-p", "demo") == 1
    err = capsys.readouterr().err
    assert "writes_outside_repo" in err and "--approve" in err
    assert "workflow" not in yaml.safe_load(paths.project_config("demo").read_text())
    # --approve records the stage
    assert run("assign", "in_progress", "dangerous", "-p", "demo", "--approve") == 0
    cfg = config_mod.load("demo")
    assert cfg.mcp.parsed()["dangerous"].approved_stages == ["in_progress"]
    assert cfg.workflow.get("in_progress").mcp == ["dangerous"]
    # interactive: answering n refuses, y approves
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    answers = iter(["n", "y"])
    monkeypatch.setattr("builtins.input", lambda *_: next(answers))
    assert run("assign", "review", "dangerous", "-p", "demo") == 1
    assert run("assign", "review", "dangerous", "-p", "demo") == 0
    assert config_mod.load("demo").mcp.parsed()["dangerous"].approved_stages == ["in_progress", "review"]


def test_machine_wide_edit_enable_disable_remove(proj):
    run("add", "m", "--command", "x")
    assert run("edit", "m", "--description", "d") == 0
    assert machine()["m"]["description"] == "d"
    assert run("disable", "m") == 0
    assert machine()["m"]["enabled"] is False
    assert run("enable", "m") == 0
    assert machine()["m"]["enabled"] is True
    assert run("remove", "m") == 0
    assert "m" not in machine()


def test_remove_machine_wide_refused_when_project_stage_uses_it(proj, capsys):
    run("add", "m", "--command", "x")
    assert run("assign", "in_progress", "m", "-p", "demo") == 0
    assert run("remove", "m") == 1
    assert "in_progress" in capsys.readouterr().err
    assert "m" in machine()


def test_assign_failed_check_records_no_approval(proj, monkeypatch):
    run("add", "dangerous", "--command", "x", "--writes-outside-repo")
    from koi import settings

    def boom(*a, **k):
        raise ValueError("bad")

    monkeypatch.setattr(settings, "check_text", boom)
    before = paths.project_config("demo").read_text()
    assert run("assign", "in_progress", "dangerous", "-p", "demo", "--approve") == 1
    assert paths.project_config("demo").read_text() == before


def test_assign_comments_outside_workflow_survive(proj):
    """Documented behaviour: assign rewrites the workflow block, so comments inside it are lost; others stay."""
    run("add", "fs", "--command", "x")
    run("add", "web", "--url", "https://x.example/mcp")
    p = paths.project_config("demo")
    assert run("assign", "in_progress", "fs", "-p", "demo") == 0
    lines = p.read_text().splitlines(keepends=True)
    i = next(n for n, line in enumerate(lines) if line.startswith("workflow:"))
    lines.insert(i + 1, "  # inside workflow\n")
    p.write_text("# outside workflow\n" + "".join(lines))
    assert run("assign", "in_progress", "fs", "web", "-p", "demo") == 0
    text = p.read_text()
    assert "# outside workflow" in text
    assert "# inside workflow" not in text
    stages = {str(s["id"]): s for s in yaml.safe_load(text)["workflow"]}
    assert stages["in_progress"]["mcp"] == ["fs", "web"]
    config_mod.load("demo")


def test_enable_disable_machine_wide_server_for_one_project(proj):
    run("add", "fs", "--command", "x")
    assert run("disable", "fs", "-p", "demo") == 0
    assert project()["fs"] == {"enabled": False}
    assert machine()["fs"]["command"] == "x" and "enabled" not in machine()["fs"]
    assert run("enable", "fs", "-p", "demo") == 0
    assert project()["fs"] == {"enabled": True}
    config_mod.load("demo")  # the merged config still validates
