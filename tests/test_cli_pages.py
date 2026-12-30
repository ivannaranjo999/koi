"""The commands that replace the old dashboard pages (T-476), run without a terminal, an editor, or a host:
`get workflow -o yaml`, `set workflow`, `get role`, `set role`, `get runs`, `describe project`, `get release`."""
import io
import json
import sys

import pytest
import yaml

from koi import cli, config as config_mod, paths, projects, prompts, settings, workflow as w
from koi.board import Board
from koi.store import Store

STAGES = ("- id: backlog\n  roles: [builder]\n  on_pass: in_progress\n"
          "- id: in_progress\n  roles: [uiux]\n  on_pass: done\n"
          "- id: done\n  kind: automatic\n")


@pytest.fixture(params=["host", "kai"])
def proj(repo, monkeypatch, request):
    projects.init_project(repo, "demo")
    monkeypatch.delenv("EDITOR", raising=False)
    monkeypatch.delenv("VISUAL", raising=False)
    monkeypatch.chdir(paths.home())
    if request.param == "kai":
        monkeypatch.setenv("KOI_KAI", "1")
    else:
        monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    return config_mod.load("demo")


def koi(*argv) -> int:
    return cli.main(["-p", "demo", "--no-input", *argv])


def pipe(monkeypatch, text: str) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO(text))


def saved() -> str:
    return paths.project_config("demo").read_text()


# ------------------------------------------------------------------ workflow
def test_workflow_set_from_a_file_and_from_stdin(proj, tmp_path, monkeypatch):
    f = tmp_path / "wf.yaml"
    f.write_text(STAGES)
    assert koi("set", "workflow", "--from", str(f)) == 0
    assert config_mod.load("demo").workflow.ids == ["backlog", "in_progress", "done"]
    pipe(monkeypatch, "design\n")
    assert koi("set", "workflow", "--from", "-") == 0
    assert settings.read_path("project", "demo", ["workflow"]) == (True, "design")


@pytest.mark.parametrize("text, says", [
    ("", "is empty"), ("- id: [", "not valid YAML"), ("nonsense\n", "nonsense"), ("7\n", ""), ("- 7\n", ""),
    (STAGES.replace("on_pass: done", "on_pass: nowhere"), "nowhere"),
    (STAGES.replace("[uiux]", "[ghost]"), "unknown role 'ghost'")])
def test_workflow_set_invalid_changes_nothing(proj, monkeypatch, capsys, text, says):
    before = saved()
    pipe(monkeypatch, text)
    assert koi("set", "workflow", "--from", "-") == 1
    err = capsys.readouterr().err
    assert "the workflow was not changed" in err and "\n  - " in err and says in err
    assert saved() == before


def test_workflow_set_does_not_strand_tickets(proj, monkeypatch, capsys):
    pipe(monkeypatch, STAGES.replace("on_pass: done", "on_pass: testing\n- id: testing\n  roles: [reviewer]"))
    assert koi("set", "workflow", "--from", "-") == 0
    board = Board.for_config(proj)
    t = board.create("Being tested", "", status="testing")
    before = saved()
    pipe(monkeypatch, STAGES)
    with pytest.raises(SystemExit) as e:
        koi("set", "workflow", "--from", "-")
    assert "--move-to" in str(e.value) and saved() == before and board.get(t.id).status == "testing"
    pipe(monkeypatch, STAGES)
    assert koi("set", "workflow", "--from", "-", "--move-to", "in_progress") == 0
    assert board.get(t.id).status == "in_progress"


@pytest.mark.parametrize("preset", w.PRESETS)
def test_workflow_yaml_is_the_same_workflow_when_set_again(proj, monkeypatch, capsys, preset):
    assert koi("set", "workflow", preset) in (0, None)
    want = config_mod.load("demo").workflow
    capsys.readouterr()
    assert koi("get", "workflow", "-o", "yaml") == 0
    out, err = capsys.readouterr()
    assert isinstance(yaml.safe_load(out), list) and preset in err
    pipe(monkeypatch, out)
    assert koi("set", "workflow", "--from", "-") == 0
    assert config_mod.load("demo").workflow.stages == want.stages
    capsys.readouterr()
    assert koi("get", "workflow", "-o", "yaml") == 0 and capsys.readouterr().out == out


@pytest.mark.parametrize("argv", [
    ["set", "workflow"], ["set", "workflow", "--from", "x", "--stage", "review"], ["get", "workflow", "--from", "x"],
    ["set", "workflow", "default", "--from", "x"], ["set", "role", "reviewer"], ["set", "role"], ["set", "role", "--default"],
    ["set", "role", "reviewer", "--default", "--from", "x"], ["edit", "workflow", "--from", "x"]])
def test_wrong_flags_are_usage_errors(proj, argv):
    with pytest.raises(SystemExit) as e:
        koi(*argv)
    assert e.value.code == 2


def test_a_file_that_cannot_be_read(proj, tmp_path):
    (tmp_path / "bin").write_bytes(b"\xff\xfe\x00")
    for name in ("missing", "bin"):
        for argv in (["set", "workflow"], ["set", "role", "reviewer"]):
            with pytest.raises(SystemExit, match="cannot read"):
                koi(*argv, "--from", str(tmp_path / name))


# ------------------------------------------------------------------ roles
def test_role_show_prints_the_text_in_use(proj, monkeypatch, capsys):
    assert koi("get", "role", "reviewer") == 0
    out, err = capsys.readouterr()
    assert out == prompts.builtin_text("reviewer") and "built-in" in err
    pipe(monkeypatch, "Test it.")
    assert koi("set", "role", "reviewer", "--from", "-") == 0
    capsys.readouterr()
    assert koi("get", "role", "reviewer") == 0
    out, err = capsys.readouterr()
    assert out == "Test it.\n" and "project's own" in err
    assert koi("get", "role", "ghost") == 1 and "no role 'ghost'" in capsys.readouterr().err


def test_role_set_makes_a_custom_role(proj, tmp_path):
    f = tmp_path / "docs.md"
    f.write_text("Write docs.\n")
    assert koi("set", "role", "docs", "--from", str(f)) == 0
    assert prompts.role_kind("docs", paths.project_roles_dir("demo")) == "custom"
    with pytest.raises(SystemExit, match="bad role name"):
        koi("set", "role", "../evil", "--from", str(f))


@pytest.mark.parametrize("text", ["", " \n", "x" * 200_001])
def test_role_set_refuses_empty_and_huge_text(proj, monkeypatch, capsys, text):
    pipe(monkeypatch, text)
    assert koi("set", "role", "reviewer", "--from", "-") == 1
    assert "reviewer was not changed" in capsys.readouterr().err
    assert not (paths.project_roles_dir("demo") / "reviewer.md").exists()


# ------------------------------------------------------------------ runs, summary, release
def test_logs_list(proj, capsys):
    assert koi("get", "runs") == 0
    out, err = capsys.readouterr()
    assert out == "" and "No runs yet" in err
    store = Store(proj.db_path)
    for tid, role in (("T-1", "builder"), ("T-2", "tester"), ("T-2", "reviewer")):
        store.update_run(store.add_run(tid, role, "sonnet"), status="finished", outcome="success", cost_usd=0.4)
    assert koi("get", "runs") == 0
    rows = [ln.split() for ln in capsys.readouterr().out.splitlines()]
    assert rows[0] == ["RUN", "TICKET", "ROLE", "STATUS", "COST", "STARTED"]
    assert [r[0] for r in rows[1:]] == ["3", "2", "1"]
    assert rows[1][:6] == ["3", "T-2", "reviewer", "finished,", "success", "$0.40"]
    assert koi("get", "runs", "t2", "-n", "1") == 0
    assert [ln.split()[0] for ln in capsys.readouterr().out.splitlines()] == ["RUN", "3"]
    with pytest.raises(SystemExit) as e:
        koi("logs")
    assert e.value.code == 2


def test_describe_project_ends_with_the_summary(proj, capsys):
    assert koi("describe", "project") == 0
    out, err = capsys.readouterr()
    assert "Name: " in out and "SUMMARY" not in out and err.count("\n") == 1 and "No project summary yet" in err
    Board.for_config(proj).summary_path.write_text("# demo\nA fish pond.")
    assert koi("describe", "project", "demo") == 0
    assert capsys.readouterr().out.endswith("\n\nSUMMARY (what agents read)\n# demo\nA fish pond.\n")


def test_show_release_lists_what_waits(proj, capsys):
    assert koi("get", "release") == 0
    assert "nothing" in capsys.readouterr().out
    t = Board.for_config(proj).create("Dark mode", "", status="done")
    Store(proj.db_path).set("unreleased_tickets", json.dumps([t.id]))
    assert koi("get", "release") == 0
    out = capsys.readouterr().out
    assert f"{t.id}  Dark mode" in out and "No release decisions recorded yet." in out


# ------------------------------------------------------------------ the whole table
@pytest.mark.parametrize("command", """get config|get config dashboard_device_days|set config dashboard_device_days 5|set config dashboard_device_days --default
set config runner.mounts []|get skills|set role tester skills=|approve DATA A1|delete todo DATA A1|dash --lan|dash --no-lan
create device|get devices|delete device x|get workflow|set workflow default|set workflow --stage in_progress tool=codex
get roles|describe role tester|set role tester --default|get mcp|create mcp x|set mcp x|edit mcp x|delete mcp x|set mcp x enabled=true
set workflow --stage in_progress mcp=x --approve|run mcp x|describe mcp x|get models|describe cost|get digest|create release|get jobs|describe job selfcheck
run job selfcheck""".replace("\n", "|").split("|"))
def test_the_other_page_actions_have_a_command(command):
    assert cli.parse(command.split()).fn


def test_help_names_the_new_verbs(capsys):
    for argv, words in ((["set", "workflow", "-h"], ("--from", "--stage", "one builder session")), (["set", "role", "-h"], ("skills", "--from")),
                        (["logs", "-h"], ("--events",)), (["get", "config", "-h"], ("--path", "--show-origin"))):
        with pytest.raises(SystemExit):
            cli.main(argv)
        out = " ".join(capsys.readouterr().out.split())
        assert all(word in out for word in words), argv
