"""`koi create|set|edit|delete` of projects, skills, MCP servers and devices, `koi create release` (T-611)."""
import builtins
import sys

import pytest
import yaml

from koi import cli, config as config_mod, devices, mcp_probe, paths, projects
from koi.board import Board
from koi.commands import editor

TOKEN = "tok-very-secret-1"


@pytest.fixture
def proj(repo, monkeypatch):
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    monkeypatch.setattr(builtins, "input", lambda p="": pytest.fail("prompted"))
    monkeypatch.setattr(mcp_probe, "probe", lambda s, **k: mcp_probe.ProbeResult(
        server=s.name, status="ok", checked_at="2026-01-01T00:00:00+00:00"))
    projects.init_project(repo, "demo")
    monkeypatch.chdir(repo)
    return "demo"


def koi(*argv) -> int:
    try:
        return cli.main(list(argv))
    except SystemExit as e:
        return e.code


def servers(project=True) -> dict:
    data = yaml.safe_load((paths.project_config("demo") if project else paths.global_config()).read_text())
    return (data if project else data.get("defaults", {})).get("mcp", {}).get("servers", {})


# ------------------------------------------------------------------ projects and releases
def test_create_project_from_an_idea(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    monkeypatch.setattr(config_mod, "load_global", lambda: config_mod.GlobalConfig(projects_root=str(tmp_path / "root")))
    assert koi("--no-input", "create", "project", "pond", "--idea", "Fish", "--no-auto-merge", "--tool", "codex") == 0
    cfg = config_mod.load("pond")
    assert cfg.tool == "codex" and not cfg.git.auto_merge and Board.for_config(cfg).get("T-1").title == "Fish"
    assert "AI tool codex; idea queued" in capsys.readouterr().out


def test_create_project_takes_the_name_and_the_options_of_a_repository(repo, monkeypatch):
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    assert koi("--no-input", "create", "project", "shop", "--repo", str(repo), "--auto-merge", "--verify", "make t", "--runner", "local") == 0
    cfg = config_mod.load("shop")
    assert cfg.git.auto_merge and cfg.commands.verify == "make t" and cfg.runner.kind == "local"


@pytest.mark.parametrize("argv, says", [
    ([], "NAME or --repo PATH"), (["--yes"], "NAME or --repo PATH"),
    (["x", "--auto-merge"], "--auto-merge needs --repo"), (["x", "--verify", "true"], "--verify needs --repo"),
    (["--repo", ".", "--idea", "a"], "--idea goes without --repo"), (["--repo", ".", "--no-auto-merge"], "--no-auto-merge goes without --repo")])
def test_create_project_refuses_what_does_not_fit(monkeypatch, capsys, argv, says):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    assert koi("create", "project", *argv) == 2
    assert says in capsys.readouterr().err and config_mod.projects() == []


@pytest.mark.parametrize("argv", [["project", "demo"], ["project"], ["release"], ["release", "v1.0.0"]])
def test_what_cannot_be_deleted_says_why_in_one_line(proj, capsys, argv):
    assert koi("delete", *argv) == 2
    err = capsys.readouterr().err
    assert "cannot" in err and err.count("\n") == 1 and config_mod.projects()


def test_create_release_says_why_nothing_was_released(proj, capsys):
    assert koi("create", "release", "--version", "nope") == 1
    out = capsys.readouterr().out
    assert out.strip() and not out.startswith("released")


# ------------------------------------------------------------------ dry runs
def test_dry_runs_delete_nothing(proj, capsys, tmp_path):
    src = tmp_path / "swim"
    src.mkdir()
    (src / "SKILL.md").write_text("---\nname: swim\ndescription: Swim\n---\nSwim.\n")
    did, _ = devices.redeem(devices.new_pairing_code(), "my phone")
    assert koi("create", "skill", str(src)) == koi("create", "mcp", "docs", "--command", "x", "-p", "demo") == 0
    capsys.readouterr()
    for argv, says in ((["skill", "swim"], "would remove user skill swim"), (["mcp", "docs", "-p", "demo"], "would remove docs"),
                       (["device", did], "my phone"), (["device", "--all"], "my phone")):
        assert koi("delete", *argv, "--dry-run") == 0 and says in capsys.readouterr().out
    assert (paths.skills_dir() / "swim").is_dir() and "docs" in servers() and devices.list_devices()
    assert koi("set", "role", "builder", "skills=swim") == koi("set", "workflow", "--stage", "in_progress", "mcp=docs") == 0
    capsys.readouterr()
    assert koi("delete", "skill", "swim", "--dry-run") == 1 and "role builder" in capsys.readouterr().err
    assert koi("delete", "mcp", "docs", "-p", "demo", "--dry-run") == 1 and "in_progress" in capsys.readouterr().err


# ------------------------------------------------------------------ mcp
def test_set_mcp_takes_options_and_enabled_together(proj, capsys):
    assert koi("create", "mcp", "docs", "--command", "x", "-p", "demo") == 0
    assert koi("set", "mcp", "docs", "enabled=false", "--command", "y", "-p", "demo") == 0
    assert (servers()["docs"]["command"], servers()["docs"]["enabled"]) == ("y", False)
    before = paths.project_config("demo").read_text()
    for argv in (["enabled=maybe"], ["enabled="], ["color=red"]):
        assert koi("set", "mcp", "docs", *argv, "-p", "demo") == 2
    assert koi("create", "mcp", "other", "--command", "x", "--from", "f.json") == 2
    assert "belong to --import" in capsys.readouterr().err and paths.project_config("demo").read_text() == before


@pytest.fixture
def docs(proj, monkeypatch):
    """A server with secrets where people put them by mistake; `edit(change)` runs koi edit mcp and returns (code, shown text)."""
    monkeypatch.setenv("SRC", "stored-secret-9")
    assert koi("create", "mcp", "docs", "--command", "npx", "--arg=-y", f"--arg=API_TOKEN={TOKEN}", "--arg=stored-secret-9", "--env", f"A={TOKEN}",
               "--env", "B=other", "--secret-env", "DOCS_KEY", "--secret-from-env", "SRC", "-p", "demo") == 0

    def edit(change, *argv):
        seen = []

        def run(path):
            seen.append(path.read_text())
            path.write_text(change(seen[-1]))
            return 0
        monkeypatch.setattr(editor, "run", run)
        return koi("edit", "mcp", "docs", *(argv or ("-p", "demo"))), seen[0] if seen else ""
    return edit


def test_edit_mcp_hides_secrets_and_keeps_them(docs, capsys):
    old = servers()["docs"]
    capsys.readouterr()
    code, text = docs(lambda t: t.replace("command: npx", "command: uvx").replace("- -y\n", ""))
    out, err = capsys.readouterr()
    assert code == 0 and "DOCS_KEY" in text
    for secret in (TOKEN, "stored-secret-9", "other"):
        assert secret not in text + out + err
    assert servers()["docs"] == {**old, "command": "uvx", "args": old["args"][1:]}


def test_edit_mcp_changes_and_removes_values(docs):
    def change(text):
        d = yaml.safe_load(text)
        d["env"] = {"B": d["env"]["B"], "C": "new"}
        del d["secret_env"]
        return yaml.safe_dump(d)
    assert docs(change)[0] == 0
    assert servers()["docs"]["env"] == {"B": "other", "C": "new"} and "secret_env" not in servers()["docs"]
    assert docs(lambda t: yaml.safe_dump({**yaml.safe_load(t), "env": {}}))[0] == 0
    assert "env" not in servers()["docs"]


@pytest.mark.parametrize("change", [
    lambda t: "command: [", lambda t: "- a\n", lambda t: t + "colour: red\n", lambda t: t.replace("command: npx", "command: ''"),
    lambda t: t.replace("API_TOKEN=***", "OTHER_TOKEN=***"), lambda t: t + "enabled: 7\n",
    lambda t: t.replace("env:\n", "env:\n  NEW: '***'\n")])  # *** typed for a new key gets no other key's secret
def test_edit_mcp_saves_only_what_is_valid(docs, capsys, change):
    before = paths.project_config("demo").read_text()
    assert docs(change)[0] == 1
    assert paths.project_config("demo").read_text() == before and TOKEN not in capsys.readouterr().err


def test_edit_mcp_needs_a_server_at_this_level(docs, capsys):
    assert docs(lambda t: t, "-p", "demo")[0] == 0 and "no changes" in capsys.readouterr().out
    code, text = docs(lambda t: t, "--project=")
    assert code == 1 and text == "" and "use -p NAME" in capsys.readouterr().err


def test_a_project_may_edit_its_part_of_a_machine_wide_server(docs):
    assert koi("create", "mcp", "web", "--url", "https://x.example/mcp") == 0
    assert koi("set", "mcp", "web", "enabled=false", "-p", "demo") == 0 and servers()["web"] == {"enabled": False}
    assert koi("set", "mcp", "web", "--description", "d", "-p", "demo") == 0
    assert servers()["web"] == {"enabled": False, "description": "d"} and "enabled" not in servers(False)["web"]
