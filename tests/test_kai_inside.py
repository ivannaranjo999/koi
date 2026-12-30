"""The koi command inside kAI's container, `KOI_KAI=1` (T-452)."""
import argparse
import datetime as dt
import io
import json
import os
import sys

import pytest
import yaml

from koi import cli, config as config_mod, doctor, gates, paths, projects, usage
from koi.board import Board
from koi.kai import home, inside, permissions
from koi.store import Store
from koi.things import table
from koi.workflow import default_workflow


@pytest.fixture
def proj(repo, monkeypatch):
    """A project whose repo is read-only, seen from ~/.koi like kAI does."""
    projects.init_project(repo, "demo")
    cfg = config_mod.load("demo")
    monkeypatch.setenv("KOI_KAI", "1")
    paths.state_dir().mkdir(parents=True, exist_ok=True)
    monkeypatch.delenv("VISUAL", raising=False)
    monkeypatch.delenv("EDITOR", raising=False)
    monkeypatch.chdir(paths.home())
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    folders = [repo, *(p for p in repo.rglob("*") if p.is_dir())]
    for f in folders:
        f.chmod(0o555)
    yield cfg
    for f in folders:
        f.chmod(0o755)


def state(age_s: int = 0, running: bool = True, pid: int = 0) -> None:
    at = dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=age_s)
    paths.state_json().write_text(json.dumps(
        {"supervisor": {"running": running, "pid": pid or os.getpid(), "updated": at.isoformat()}, "projects": {}}))


# ------------------------------------------------------------------ running or stopped
@pytest.mark.parametrize("write, runs", [
    (lambda: state(), True), (lambda: state(age_s=300), False), (lambda: state(running=False), False),
    (lambda: None, False), (lambda: paths.state_json().write_text("[]"), False)])
def test_running_comes_from_a_fresh_state_file(proj, monkeypatch, write, runs):
    write()
    paths.pid_file().write_text(str(os.getppid()))  # alive here, but it is the host's number
    monkeypatch.setattr(os, "kill", lambda *a: pytest.fail("looked at a pid of the host"))
    assert bool(cli._pid_alive()) is runs


def test_status_says_running_and_stopped(proj, capsys):
    state()
    assert cli.main(["status"]) == 0
    fresh = capsys.readouterr().out
    state(age_s=300)
    assert cli.main(["status"]) == 0
    stale = capsys.readouterr().out
    assert "stopped" not in fresh and "stopped" in stale


def test_the_pid_cannot_be_signalled(proj):
    state()
    with pytest.raises(ProcessLookupError):
        os.kill(cli._pid_alive(), 0)


def test_host_still_uses_the_pid(proj, monkeypatch):
    monkeypatch.delenv("KOI_KAI")
    state()
    paths.pid_file().write_text(str(os.getppid()))
    assert cli._pid_alive() == os.getppid()
    paths.pid_file().unlink()
    assert cli._pid_alive() is None


# ------------------------------------------------------------------ what works here
def _subparsers(parser):
    return next((a.choices for a in parser._actions if isinstance(a, argparse._SubParsersAction)), {})


def test_every_command_is_classified():
    top = _subparsers(cli._build_parser())
    names = set(top) | set(_subparsers(top["system"]))
    groups = [inside.WORKS, inside.HOST, set(inside.MIXED), set(table.verbs())]
    assert names == set().union(*groups), "classify the new command in koi/kai/inside.py"
    assert sum(map(len, groups)) == len(names), "a command is in two groups"
    for name, verbs in inside.MIXED.items():
        choices = next(a.choices for a in top[name]._actions if a.dest == "action")
        assert set(choices) == set(verbs), f"classify the verbs of koi {name}"


@pytest.mark.parametrize("argv", [
    ["up"], ["up", "-d"], ["down"], ["dash"], ["create", "device"], ["delete", "device", "--all"], ["chat"], ["init"], ["update"],
    ["job", "run", "selfcheck"],
    ["system", "service", "status"], ["system", "image", "build"], ["system", "uninstall"], ["system", "tool", "codex"],
    ["-p", "demo", "system", "brain", "maintain"], ["system", "ci-check"]])
def test_host_commands_refuse(proj, capsys, argv):
    assert cli.main(argv) == 1
    out, err = capsys.readouterr()
    shown = " ".join(argv).replace("a b", "'a b'")
    assert err == ("koi: this does not work inside kAI's container; run this on your computer: "
                   f"koi {shown}\n") and out == ""


@pytest.mark.parametrize("argv, here", [
    (["create", "project", "x", "--idea", "a b"], ""), (["create", "project", "--repo", "/x"], ""), (["create", "release"], ""),
    (["run", "mcp"], "koi get mcp"), (["edit", "mcp", "docs"], "koi set mcp NAME")])
def test_verbs_that_need_the_host_refuse(proj, capsys, argv, here):
    assert cli.main(argv) == 1
    out, err = capsys.readouterr()
    assert f"run this on your computer: koi {' '.join(argv).replace('a b', chr(39) + 'a b' + chr(39))}\n" in err and here in err and out == ""


@pytest.mark.parametrize("editor", ["", "true"])
@pytest.mark.parametrize("argv, here", [
    (["config"], "koi set config KEY VALUE"), (["config", "secrets"], "not for secrets"), (["role", "tester"], "koi set role NAME --from -"),
    (["workflow"], "koi set workflow --from -"), (["rule", "x"], "koi set rule NAME")])
def test_edit_is_refused_and_names_what_works_here(proj, monkeypatch, capsys, editor, argv, here):
    """Also with $EDITOR: the files it opens hold commands koi runs on the host, which only a person may change."""
    monkeypatch.setenv("EDITOR", editor)
    assert cli.main(["edit", *argv]) == 1
    err = capsys.readouterr().err
    assert f"run this on your computer: koi edit {' '.join(argv)}\nhere: " in err and here in err


def test_tickets(proj, capsys):
    assert cli.main(["-p", "demo", "idea", "Dark mode", "--details", "please"]) == 0
    board = Board.for_config(proj)
    assert board.get("T-001").title == "Dark mode"
    for argv in (["set", "T-1", "priority=1"], ["pause", "T-1"], ["resume", "T-1"], ["retry", "T-1", "--to", "planned"],
                 ["pause"], ["resume"], ["get", "tickets"], ["get", "T-1"], ["get", "jobs"], ["get", "projects"], ["get", "digest"]):
        assert cli.main(argv) == 0, argv
    assert board.get("T-001").priority == 1


def test_todo(proj, capsys):
    board = Board.for_config(proj)
    t = board.create("Asks", "", status="needs_human")
    board.update(t.id, human_actions=[{"id": "A1", "what": "Flip a switch", "status": "open"}])
    assert cli.main(["get", "todo"]) == 0
    assert "Flip a switch" in capsys.readouterr().out
    assert cli.main(["approve", t.id, "A1"]) == 0
    assert "resolved" in capsys.readouterr().out


def test_gates(proj, capsys):
    board = Board.for_config(proj)
    assert cli.main(["-p", "demo", "set", "workflow", "design"]) == 0
    ids = [board.create("Card", "", status="approve").id for _ in range(2)]
    for tid in ids:
        board.update(tid, gate=gates.new_gate(None, "approve", [], None, "2026-12-23T10:00:00+00:00"))
    for argv in (["get", "todo"], ["describe", "todo", ids[0], "G1"], ["approve", ids[0], "G1"],
                 ["answer", ids[1], "smaller"]):
        assert cli.main(["-p", "demo", *argv]) == 0, argv
    assert [board.get(i).meta["gate"]["state"] for i in ids] == ["approved", "answered"]


def test_settings(proj):
    assert cli.main(["set", "config", "kai.model", "sonnet"]) == 0
    assert cli.main(["-p", "demo", "set", "config", "billing.max_parallel", "2"]) == 0
    assert cli.main(["set", "workflow", "default"]) == 0 and cli.main(["get", "workflow"]) == 0
    assert cli.main(["get", "roles"]) == 0 and cli.main(["get", "skills"]) == 0
    assert config_mod.load_global().kai.model == "sonnet"
    cfg = config_mod.load("demo")
    assert cfg.billing.max_parallel == 2 and "review" in cfg.workflow.ids


def test_add_a_tester_and_go_back(proj, monkeypatch, capsys):
    """The two flows of `Change the workflow` in the brief: preview, then the same command without --dry-run."""
    def koi(*argv, text=""):
        monkeypatch.setattr(sys, "stdin", io.StringIO(text))
        code = cli.main(["-p", "demo", *argv])
        return code, capsys.readouterr().out

    file = paths.project_config("demo")
    stages = yaml.safe_load(koi("get", "workflow", "-o", "yaml")[1])
    review = next(s for s in stages if s["id"] == "review")
    review["on_pass"] = "testing"
    stages.insert(stages.index(review) + 1, {"id": "testing", "title": "Testing", "roles": ["my-tester"],
                                             "on_pass": "ready_to_merge", "on_fail": "in_progress"})
    text, before = yaml.safe_dump(stages, sort_keys=False), file.read_bytes()
    assert koi("set", "workflow", "--from", "-", "--dry-run", text=text)[0] == 1  # the role comes first
    assert koi("set", "role", "my-tester", "--from", "-", text="# Role: my tester\n\nYou test one change.\n")[0] == 0
    code, out = koi("set", "workflow", "--from", "-", "--dry-run", text=text)
    old, new = out.split("after (custom):")
    assert code == 0 and "my-tester" not in old and "my-tester" in new and file.read_bytes() == before
    assert koi("set", "workflow", "--from", "-", text=text)[0] == 0
    assert "validation: ok" in koi("get", "workflow")[1]
    assert config_mod.load("demo").workflow.get("testing").roles == ["my-tester"]

    before = file.read_bytes()
    code, out = koi("set", "workflow", "default", "--dry-run")
    assert code == 0 and "after (default):" in out and file.read_bytes() == before
    assert koi("set", "workflow", "default")[0] == 0
    assert config_mod.load("demo").workflow == default_workflow()


def test_the_brief_previews_a_workflow_before_it_saves():
    brief = home.BRIEF.read_text().split("## Change the workflow")[1].split("\n## ")[0]
    assert "before and after" in brief and "ask" in brief
    assert brief.index("set workflow --from - --dry-run") < brief.index("without `--dry-run`")
    assert brief.index("set workflow default --dry-run`") < brief.index("set workflow default`")
    rules = permissions.allow_rules(["demo"])
    assert not [r for r in rules if "koi set" in r or "demo set" in r]


# ------------------------------------------------------------------ secrets
def test_secrets_are_not_written(proj, capsys):
    before = paths.secrets_env().read_text()
    assert cli.main(["set", "config", "GEMINI_API_KEY", "s3cret"]) == 1
    err = capsys.readouterr().err
    assert "run this on your computer: koi set config GEMINI_API_KEY\n" in err and "s3cret" not in err.split("koi: ")[-1]
    assert cli.main(["-p", "demo", "set", "config", "GEMINI_API_KEY", "--default"]) == 1
    assert "koi -p demo set config" in capsys.readouterr().err
    assert paths.secrets_env().read_text() == before


def test_lists_say_hidden(proj, capsys):
    assert cli.main(["get", "config", "GEMINI_API_KEY"]) == 0
    assert capsys.readouterr().out == "hidden from kAI\n"


def test_mcp_add_keeps_the_definition_only(proj, monkeypatch, capsys):
    monkeypatch.setenv("VALUE", "s3cret")
    argv = ["create", "mcp", "docs", "--url", "https://x.example/mcp", "--secret-header", "Authorization=DOCS_TOKEN",
            "--secret-from-env", "VALUE", "-p", "demo"]
    assert cli.main(argv) == 0
    out, err = capsys.readouterr()
    assert "values of DOCS_TOKEN are hidden from kAI" in err and "koi run mcp docs -p demo" in out
    assert "s3cret" not in out + err + paths.project_env("demo").read_text()
    assert cli.main(["get", "mcp", "-p", "demo"]) == 0
    assert "DOCS_TOKEN: hidden from kAI" in capsys.readouterr().out


def test_mcp_import_does_not_copy_secrets(proj, tmp_path, capsys):
    from koi import mcp_import_cli

    before = paths.secrets_env().read_text()
    mcp_import_cli._import_secrets(argparse.Namespace(store_secrets=True), "global_default", None, {"X_TOKEN": "s3cret"})
    assert "X_TOKEN not copied" in capsys.readouterr().err and paths.secrets_env().read_text() == before


# ------------------------------------------------------------------ doctor
def test_doctor(proj, monkeypatch, capsys):
    monkeypatch.setattr(usage, "fetch_raw", lambda *a, **k: "Current session: 1% used")
    for check in ("check_runner", "check_credentials", "check_mcp"):
        monkeypatch.setattr(doctor, check, lambda cfg: pytest.fail("needs the host"))
    store = Store(proj.db_path)
    cli.main(["doctor"])
    out = capsys.readouterr().out
    assert "hidden from kAI" in out and "missing" not in out and "not reachable" not in out
    assert "koi -p demo doctor" in out
    from koi import autoideas
    assert store.get(autoideas.HEALTH_KEY) is None  # `koi status` on the host keeps its own alerts
