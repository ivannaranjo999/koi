"""T-210: the koi command line, laid out like docker's: common commands, noun groups with the same verbs,
`koi` alone = status, and every older name still working as a hidden alias."""
import builtins
import json
import sys

import pytest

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
def test_idea_goes_to_the_planner_and_ready_skips_it(proj, capsys):
    assert koi("idea", "Dark", "mode", "-P", "2") == 0
    assert koi("idea", "Bump", "deps", "--ready", "--role", "programmer", "--depends", "1", "--bug") == 0
    out = capsys.readouterr().out
    assert "T-001 created; the planner picks it up next" in out
    assert "T-002 created [planned] as a bug" in out
    t1, t2 = board(proj).get("T-001"), board(proj).get("T-002")
    assert (t1.status, t1.priority, t1.kind) == ("backlog", 2, "feature")
    assert (t2.status, t2.role, t2.kind, t2.depends_on) == ("planned", "programmer", "bug", ["T-001"])


def test_idea_details_file(proj, tmp_path):
    f = tmp_path / "body.md"
    f.write_text("## Plan\nDo it.\n")
    assert koi("idea", "With", "body", "--details-file", str(f), "--details", "extra") == 0
    body = board(proj).get("T-001").body
    assert "## Plan\nDo it." in body and "## Details\nextra" in body


@pytest.mark.parametrize("old", [["goal", "Old", "way"], ["new", "Old", "way", "--status", "planned"]])
def test_old_idea_names_still_work(proj, old):
    assert koi(*old) == 0
    assert board(proj).get("T-001").title == "Old way"


# ------------------------------------------------------------------ ls (was queue)
def _tickets(proj):
    b = board(proj)
    b.create("Plan me", "", status="backlog", priority=3)
    b.create("Build me", "", status="planned", priority=1, kind="bug")
    b.create("Test me", "", status="testing", priority=2)
    b.create("Old", "", status="done", priority=2)
    b.create("Part", "", status="planned", priority=3, parent="T-001")
    return b


def test_ls_lists_open_tickets_closest_to_done_first(proj, capsys):
    _tickets(proj)
    assert koi("ls") == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].split() == ["ID", "P", "KIND", "STAGE", "NOW", "COST", "TITLE"]
    assert [ln.split()[0] for ln in lines[1:]] == ["T-003", "T-002", "T-005", "T-001"]


def test_ls_filters_quiet_and_json(proj, capsys):
    _tickets(proj)
    assert koi("ls", "-q", "-a") == 0
    assert capsys.readouterr().out.split() == ["T-003", "T-002", "T-005", "T-001", "T-004"]
    assert koi("ls", "-q", "--bug") == 0
    assert capsys.readouterr().out.split() == ["T-002"]
    assert koi("ls", "-q", "-s", "planned,testing", "-P", "1", "-P", "2") == 0
    assert capsys.readouterr().out.split() == ["T-003", "T-002"]
    assert koi("ls", "-q", "--parent", "1") == 0
    assert capsys.readouterr().out.split() == ["T-005"]
    assert koi("ls", "--json", "-s", "done") == 0
    rows = json.loads(capsys.readouterr().out)
    assert rows == [{"id": "T-004", "status": "done", "priority": 2, "kind": "feature", "title": "Old",
                     "parent": None, "note": ""}]


def test_ls_unknown_status_is_a_usage_error(proj, capsys):
    with pytest.raises(SystemExit) as e:
        koi("ls", "-s", "nope")
    assert e.value.code == 2
    assert "unknown status nope" in capsys.readouterr().err


def test_ls_notes_come_from_the_queue_snapshot(proj, capsys, monkeypatch):
    from koi.store import Store

    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: 1)
    _tickets(proj)
    snap = {"now": {"agents_used": 1, "agents_max": 2},
            "running": [{"id": "T-003", "role": "tester", "model": "haiku"}],
            "next": [{"rank": 1, "id": "T-002"}],
            "waiting": [{"code": "usage_gate", "entries": [{"id": "T-001", "reasons": [
                {"code": "usage_gate", "text": "a very long sentence about both usage windows"}]}]},
                        {"code": "same_files", "entries": [{"id": "T-005", "reasons": [
                            {"code": "same_files", "text": "src/a.py (T-003 has it first)"}]}]}]}
    Store(proj.db_path).set("queue", json.dumps(snap))
    assert koi("ls") == 0
    out = capsys.readouterr().out
    assert out.splitlines()[0].split() == ["ID", "P", "KIND", "STAGE", "NOW", "COST", "TITLE"]
    notes = {ln.split()[0]: ln for ln in out.splitlines()[1:]}
    assert "  > running " in notes["T-003"] and "  . next 1 " in notes["T-002"]
    assert "  . usage " in notes["T-001"] and "  . same files " in notes["T-005"]
    assert koi("ls", "--json") == 0  # scripts read these: the old text stays
    assert {r["id"]: r["note"] for r in json.loads(capsys.readouterr().out)} == {
        "T-003": "running: tester (haiku)", "T-002": "next #1", "T-001": "paused for usage",
        "T-005": "waits: src/a.py (T-003 has it first)"}
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)  # a stopped koi runs nothing
    assert koi("ls") == 0 and "= stopped" in capsys.readouterr().out


@pytest.mark.parametrize("argv", [["queue"], ["ls", "--queue"]])
def test_queue_view_still_there(proj, argv, capsys):
    assert koi(*argv) == 0
    assert "No queue yet" in capsys.readouterr().out


# ------------------------------------------------------------------ edit (was move and done, plus priority/kind/title)
def test_edit_priority_kind_title(proj, capsys):
    _tickets(proj)
    assert koi("edit", "t1", "-P", "1", "--kind", "bug", "--title", "  New   title ") == 0
    t = board(proj).get("T-001")
    assert (t.priority, t.kind, t.title) == (1, "bug", "New title")
    out = capsys.readouterr().out
    assert "T-001 title: New title" in out and "T-001 priority 1 (urgent)" in out and "T-001 marked as bug" in out


def test_edit_priority_only_before_work_starts(proj, capsys):
    _tickets(proj)
    assert koi("edit", "T-003", "-P", "1") == 1
    assert "priority can only change while a ticket is backlog or planned" in capsys.readouterr().err
    assert board(proj).get("T-003").priority == 2


def test_edit_status_and_done(proj, capsys):
    _tickets(proj)
    assert koi("edit", "1", "--status", "paused") == 0
    assert board(proj).get("T-001").status == "paused"
    assert koi("edit", "2", "--status", "done") == 0
    assert board(proj).get("T-002").status == "done"


def test_edit_bad_input_is_a_usage_error(proj, capsys):
    _tickets(proj)
    for argv, msg in ((["edit", "1"], "say what to change"), (["edit", "1", "--status", "bogus"], "invalid status: 'bogus'"),
                      (["edit", "1", "-P", "9"], "from 1 (most urgent) to 5")):
        with pytest.raises(SystemExit) as e:
            koi(*argv)
        assert e.value.code == 2
        assert msg in capsys.readouterr().err


@pytest.mark.parametrize("old", [["done", "T-001"], ["move", "T-001", "done"]])
def test_old_status_names_still_work(proj, old):
    _tickets(proj)
    assert koi(*old) == 0
    assert board(proj).get("T-001").status == "done"


# ------------------------------------------------------------------ todo (was actions), show (was why)
def _with_action(proj):
    b = board(proj)
    t = b.create("Asks", "", status="needs_human")
    b.update(t.id, human_actions=[{"id": "A1", "what": "Flip a switch", "status": "open"}])
    return t.id


@pytest.mark.parametrize("argv", [["todo", "done", "T-001", "A1"], ["actions", "resolve", "T-001", "A1"]])
def test_todo_done_and_old_actions_resolve(proj, argv, capsys):
    _with_action(proj)
    assert koi("todo") == 0
    assert ["T-001", "A1", "nothing"] in [ln.split()[:3] for ln in capsys.readouterr().out.splitlines()]
    assert koi(*argv) == 0
    assert koi("todo", "ls") == 0
    assert "T-001 A1" not in capsys.readouterr().out


def test_show_has_decisions_and_why_still_works(proj, capsys):
    from koi.store import Store

    _tickets(proj)
    st = Store(proj.db_path)
    for i in range(8):
        st.decision("start", "go", f"reason {i}", ticket_id="T-001")
    assert koi("show", "1", "-n", "3") == 0
    out = capsys.readouterr().out
    assert "DECISIONS (newest first; more: koi show T-001 -n 20)" in out
    assert out.count("reason ") == 3
    assert koi("why", "T-001") == 0
    assert capsys.readouterr().out.count("reason ") == 8
    assert koi("show", "release") == 0
    assert "No release decisions recorded yet." in capsys.readouterr().out


# ------------------------------------------------------------------ groups and aliases
def test_system_group_and_old_names_reach_the_same_handler(monkeypatch):
    seen = []
    for name in ("cmd_service", "cmd_image", "cmd_brain", "cmd_issues", "cmd_uninstall", "cmd_ci_check"):
        monkeypatch.setattr(cli, name, lambda a, n=name: seen.append((n, a.cmd)) or 0)
    for argv in (["system", "service", "status"], ["service", "status"], ["system", "image", "build"],
                 ["image", "build"], ["system", "brain", "maintain"], ["brain", "maintain"],
                 ["system", "issues", "sync"], ["system", "uninstall", "--dry-run"], ["system", "ci-check"],
                 ["ci-check"]):
        assert cli.main(argv) == 0
    assert seen == [("cmd_service", "service")] * 2 + [("cmd_image", "image")] * 2 + [("cmd_brain", "brain")] * 2 + [
        ("cmd_issues", "issues"), ("cmd_uninstall", "uninstall"), ("cmd_ci_check", "ci-check"), ("cmd_ci_check", "ci-check")]


def test_ci_check_passes_cpus_through(monkeypatch):
    """The engine runs `koi ci-check --cpus N`; with the local runner and koi on PATH that is this CLI."""
    from koi import ci_parity

    got = []
    monkeypatch.setattr(ci_parity, "main", lambda argv: got.append(argv) or 0)
    assert cli.main(["ci-check", "--cpus", "4"]) == 0
    assert got == [["--ref", "HEAD", "--repo", ".", "--cpus", "4"]]


@pytest.mark.parametrize("argv, verb", [
    (["skill", "ls"], "list"), (["skill", "list"], "list"), (["skills", "list"], "list"), (["skill", "rm", "x"], "remove"),
    (["mcp", "ls"], "list"), (["mcp", "rm", "x"], "remove"), (["mcp", "remove", "x"], "remove"),
    (["job", "ls"], "list"), (["jobs", "list"], "list"), (["role", "ls"], "list"), (["config", "ls"], "list"),
    (["project", "ls"], "list"), (["project", "list"], "list"),
])
def test_short_and_long_verbs_reach_the_handler_in_its_words(monkeypatch, argv, verb):
    seen = []
    for name in ("cmd_skills", "cmd_mcp", "cmd_jobs", "cmd_role", "cmd_config", "cmd_project"):
        monkeypatch.setattr(cli, name, lambda a: seen.append(a.action) or 0)
    assert cli.main(argv) == 0
    assert seen == [verb]


def test_group_usage_error_lists_the_short_verbs(capsys):
    with pytest.raises(SystemExit):
        cli.main(["skill", "nope"])
    err = capsys.readouterr().err
    assert "  ls      every skill with its source" in err
    assert "  rm      delete one of your own skills: koi skill rm NAME" in err
    assert "More: koi skill -h" in err


def test_todo_done_without_ids_is_a_usage_error(proj, capsys):
    with pytest.raises(SystemExit) as e:
        koi("todo", "done")
    assert e.value.code == 2
    err = capsys.readouterr().err
    assert "the following arguments are required: ticket, action id" in err and "usage: koi todo" in err
