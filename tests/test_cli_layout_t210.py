"""T-210: the koi command line, laid out like docker's: common commands, noun groups with the same verbs, and
`koi` alone = status."""
import builtins
import json
import sys

import pytest

from koi.commands import config_cmd, daemon, maintenance, reports, role_cmd, workflow_cmd
from koi import cli, config as config_mod, projects
from koi.board import Board


@pytest.fixture
def proj(repo, monkeypatch):
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    monkeypatch.setattr(builtins, "input", lambda p="": pytest.fail("prompted"))
    pdir = projects.init_project(repo, "demo")
    monkeypatch.chdir(repo)
    return config_mod.load(pdir.name)


def koi(*argv) -> int:
    return cli.main(["-p", "demo", "--no-input", *argv])


def board(proj) -> Board:
    return Board.for_config(proj)


# ------------------------------------------------------------------ idea (was idea, goal and new)
def test_idea_goes_to_the_builder_and_ready_skips_it(proj, capsys):
    assert koi("idea", "Dark", "mode", "-P", "2") == 0
    assert koi("idea", "Bump", "deps", "--ready", "--role", "programmer", "--depends", "1", "--bug") == 0
    out = capsys.readouterr().out
    assert "T-1 created; the builder picks it up next" in out
    assert "T-2 created [planned] as a bug" in out
    t1, t2 = board(proj).get("T-1"), board(proj).get("T-2")
    assert (t1.status, t1.priority, t1.kind) == ("backlog", 2, "feature")
    assert (t2.status, t2.role, t2.kind, t2.depends_on) == ("planned", "programmer", "bug", ["T-1"])


def test_idea_details_file(proj, tmp_path):
    f = tmp_path / "body.md"
    f.write_text("## Plan\nDo it.\n")
    assert koi("idea", "With", "body", "--details-file", str(f), "--details", "extra") == 0
    body = board(proj).get("T-1").body
    assert "## Plan\nDo it." in body and "## Details\nextra" in body


# ------------------------------------------------------------------ ls (was queue)
def _tickets(proj):
    b = board(proj)
    b.create("Plan me", "", status="backlog", priority=3)
    b.create("Build me", "", status="planned", priority=1, kind="bug")
    b.create("Test me", "", status="testing", priority=2)
    b.create("Old", "", status="done", priority=2)
    b.create("Part", "", status="planned", priority=3, parent="T-1")
    return b


def test_ls_lists_open_tickets_closest_to_done_first(proj, capsys):
    _tickets(proj)
    assert koi("get", "tickets") == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].split() == ["ID", "P", "KIND", "STAGE", "NOW", "COST", "TITLE"]
    assert [ln.split()[0] for ln in lines[1:]] == ["T-3", "T-2", "T-5", "T-1"]


def test_ls_filters_quiet_and_json(proj, capsys):
    _tickets(proj)
    assert koi("get", "tickets", "-o", "id", "-a") == 0
    assert capsys.readouterr().out.split() == ["T-3", "T-2", "T-5", "T-1", "T-4"]
    assert koi("get", "tickets", "-o", "id", "--bug") == 0
    assert capsys.readouterr().out.split() == ["T-2"]
    assert koi("get", "tickets", "-o", "id", "-s", "planned,testing", "-P", "1", "-P", "2") == 0
    assert capsys.readouterr().out.split() == ["T-3", "T-2"]
    assert koi("get", "tickets", "-o", "id", "--parent", "1") == 0
    assert capsys.readouterr().out.split() == ["T-5"]
    assert koi("get", "tickets", "-o", "json", "-s", "done") == 0
    rows = json.loads(capsys.readouterr().out)
    assert rows == [{"id": "T-4", "status": "done", "priority": 2, "kind": "feature", "title": "Old",
                     "parent": None, "note": ""}]


def test_ls_unknown_status_is_a_usage_error(proj, capsys):
    with pytest.raises(SystemExit) as e:
        koi("get", "tickets", "-s", "nope")
    assert e.value.code == 2
    assert "unknown status nope" in capsys.readouterr().err


def test_ls_notes_come_from_the_queue_snapshot(proj, capsys, monkeypatch):
    from koi.store import Store

    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: 1)
    _tickets(proj)
    snap = {"now": {"agents_used": 1, "agents_max": 2},
            "running": [{"id": "T-3", "role": "tester", "model": "haiku"}],
            "next": [{"rank": 1, "id": "T-2"}],
            "waiting": [{"code": "usage_gate", "entries": [{"id": "T-1", "reasons": [
                {"code": "usage_gate", "text": "a very long sentence about both usage windows"}]}]},
                        {"code": "same_files", "entries": [{"id": "T-5", "reasons": [
                            {"code": "same_files", "text": "src/a.py (T-003 has it first)"}]}]}]}
    Store(proj.db_path).set("queue", json.dumps(snap))
    assert koi("get", "tickets") == 0
    out = capsys.readouterr().out
    assert out.splitlines()[0].split() == ["ID", "P", "KIND", "STAGE", "NOW", "COST", "TITLE"]
    notes = {ln.split()[0]: ln for ln in out.splitlines()[1:]}
    assert "  > running " in notes["T-3"] and "  . next 1 " in notes["T-2"]
    assert "  . usage " in notes["T-1"] and "  . same files " in notes["T-5"]
    assert koi("get", "tickets", "-o", "json") == 0  # scripts read these: the old text stays
    assert {r["id"]: r["note"] for r in json.loads(capsys.readouterr().out)} == {
        "T-3": "running: tester (haiku)", "T-2": "next #1", "T-1": "paused for usage",
        "T-5": "waits: src/a.py (T-003 has it first)"}
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)  # a stopped koi runs nothing
    assert koi("get", "tickets") == 0 and "= stopped" in capsys.readouterr().out


def test_ls_queue(proj, capsys):
    assert koi("get", "tickets", "--queue") == 0
    assert "No queue yet" in capsys.readouterr().out


# ------------------------------------------------------------------ edit (was move and done, plus priority/kind/title)
def test_edit_priority_kind_title(proj, capsys):
    _tickets(proj)
    assert koi("edit", "t1", "-P", "1", "--kind", "bug", "--title", "  New   title ") == 0
    t = board(proj).get("T-1")
    assert (t.priority, t.kind, t.title) == (1, "bug", "New title")
    out = capsys.readouterr().out
    assert "T-1 title: New title" in out and "T-1 priority 1 (urgent)" in out and "T-1 marked as bug" in out


def test_edit_priority_only_before_work_starts(proj, capsys):
    _tickets(proj)
    assert koi("edit", "T-3", "-P", "1") == 1
    assert "priority can only change while a ticket is backlog or planned" in capsys.readouterr().err
    assert board(proj).get("T-3").priority == 2


def test_edit_status_and_done(proj, capsys):
    _tickets(proj)
    assert koi("edit", "1", "--status", "paused") == 0
    assert board(proj).get("T-1").status == "paused"
    assert koi("edit", "2", "--status", "done") == 0
    assert board(proj).get("T-2").status == "done"


def test_edit_bad_input_is_a_usage_error(proj, capsys):
    _tickets(proj)
    for argv, msg in ((["edit", "1"], "say what to change"), (["edit", "1", "--status", "bogus"], "invalid status: 'bogus'"),
                      (["edit", "1", "-P", "9"], "from 1 (most urgent) to 5")):
        with pytest.raises(SystemExit) as e:
            koi(*argv)
        assert e.value.code == 2
        assert msg in capsys.readouterr().err


# ------------------------------------------------------------------ todo (was actions), show (was why)
def _with_action(proj):
    b = board(proj)
    t = b.create("Asks", "", status="needs_human")
    b.update(t.id, human_actions=[{"id": "A1", "what": "Flip a switch", "status": "open"}])
    return t.id


@pytest.mark.parametrize("argv", [["todo", "done", "T-1", "A1"], ["todo", "resolve", "T-1", "A1"]])
def test_todo_done_and_its_long_form(proj, argv, capsys):
    _with_action(proj)
    assert koi("todo") == 0
    assert ["T-1", "A1", "nothing"] in [ln.split()[:3] for ln in capsys.readouterr().out.splitlines()]
    assert koi(*argv) == 0
    assert koi("todo", "ls") == 0
    assert "T-1 A1" not in capsys.readouterr().out


def test_describe_shows_as_many_decisions_as_asked(proj, capsys):
    from koi.store import Store

    _tickets(proj)
    st = Store(proj.db_path)
    for i in range(8):
        st.decision("start", "go", f"reason {i}", ticket_id="T-1")
    assert koi("describe", "1", "-n", "3") == 0
    out = capsys.readouterr().out
    assert "DECISIONS (newest first; more: koi describe T-1 -n 20)" in out
    assert out.count("reason ") == 3
    assert koi("describe", "T-1") == 0
    assert capsys.readouterr().out.count("reason ") == 8
    assert koi("show", "release") == 0
    assert "No release decisions recorded yet." in capsys.readouterr().out


# ------------------------------------------------------------------ groups and verbs
def test_system_commands_reach_their_handlers(monkeypatch):
    seen = []
    for module, name in ((daemon, "cmd_service"), (maintenance, "cmd_image"), (reports, "cmd_brain"),
                         (maintenance, "cmd_uninstall"), (maintenance, "cmd_ci_check")):
        monkeypatch.setattr(module, name, lambda a, n=name: seen.append((n, a.cmd)) or 0)
    for argv in (["service", "status"], ["image", "build"], ["brain", "maintain"], ["uninstall", "--dry-run"], ["ci-check"]):
        assert cli.main(["system", *argv]) == 0
    assert seen == [("cmd_service", "service"), ("cmd_image", "image"), ("cmd_brain", "brain"),
                    ("cmd_uninstall", "uninstall"), ("cmd_ci_check", "ci-check")]


def test_ci_check_passes_cpus_through(monkeypatch):
    """`koi system ci-check --cpus N`: with the local runner and koi on PATH that is this CLI."""
    from koi import ci_parity

    got = []
    monkeypatch.setattr(ci_parity, "main", lambda argv: got.append(argv) or 0)
    assert cli.main(["system", "ci-check", "--cpus", "4"]) == 0
    assert got == [["--ref", "HEAD", "--repo", ".", "--cpus", "4"]]


@pytest.mark.parametrize("argv, verb", [
    (["skill", "ls"], "list"), (["skill", "list"], "list"), (["skill", "rm", "x"], "remove"),
    (["mcp", "ls"], "list"), (["mcp", "rm", "x"], "remove"), (["mcp", "remove", "x"], "remove"),
    (["job", "ls"], "list"), (["job", "list"], "list"), (["role", "ls"], "list"), (["config", "ls"], "list"),
    (["project", "ls"], "list"), (["project", "list"], "list"),
])
def test_short_and_long_verbs_reach_the_handler_in_its_words(monkeypatch, argv, verb):
    seen = []
    for module, name in ((workflow_cmd, "cmd_skills"), (workflow_cmd, "cmd_mcp"), (reports, "cmd_jobs"),
                         (role_cmd, "cmd_role"), (config_cmd, "cmd_config"), (daemon, "cmd_project")):
        monkeypatch.setattr(module, name, lambda a: seen.append(a.action) or 0)
    assert cli.main(argv) == 0
    assert seen == [verb]


def test_group_usage_error_lists_the_short_verbs(capsys):
    with pytest.raises(SystemExit):
        cli.main(["skill", "nope"])
    err = capsys.readouterr().err
    assert "  ls      every skill with the roles" in err
    assert "  rm      delete one of your own skills: koi skill rm NAME" in err
    assert "More: koi skill -h" in err


def test_todo_done_without_ids_is_a_usage_error(proj, capsys):
    with pytest.raises(SystemExit) as e:
        koi("todo", "done")
    assert e.value.code == 2
    err = capsys.readouterr().err
    assert "the following arguments are required: ticket, action id" in err and "usage: koi todo" in err
