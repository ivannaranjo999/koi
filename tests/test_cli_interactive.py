import builtins
import sys

import pytest

from koi import cli, config as config_mod, paths, projects
from koi.board import Board
from koi.store import Store


@pytest.fixture
def proj(repo, monkeypatch):
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    pdir = projects.init_project(repo, "demo")
    monkeypatch.chdir(repo)
    return config_mod.load(pdir.name)


def tty(monkeypatch, *answers):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    it = iter(answers)
    monkeypatch.setattr(builtins, "input", lambda p="": next(it))


def no_prompts(monkeypatch, tty_on=False):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: tty_on)
    monkeypatch.setattr(builtins, "input", lambda p="": pytest.fail("prompted"))


def board(proj):
    return Board(proj.board_dir)


def test_idea_args_unchanged(proj, monkeypatch, capsys):
    no_prompts(monkeypatch, True)
    assert cli.main(["idea", "a", "b", "c", "--priority", "2"]) == 0
    assert capsys.readouterr().out.strip() == "T-1 created; the builder picks it up next"
    t = board(proj).get("T-1")
    assert t.title == "a b c" and t.priority == 2


def test_idea_interactive(proj, monkeypatch, capsys):
    tty(monkeypatch, "My idea", "line1", "line2", "", "9", "4", "y", "")
    assert cli.main(["idea"]) == 0
    out = capsys.readouterr().out
    assert "Summary" in out and "created" in out
    t = board(proj).get("T-1")
    assert t.title == "My idea" and t.priority == 1 and "line2" in t.text()


def test_idea_decline(proj, monkeypatch, capsys):
    tty(monkeypatch, "x", "", "", "n", "n")
    assert cli.main(["idea"]) == 1
    assert "nothing created" in capsys.readouterr().out
    assert board(proj).tickets() == []


@pytest.mark.parametrize("argv", [["idea"], ["describe", "ticket"], ["retry"], ["set", "ticket", "status=done"], ["delete", "ticket"], ["logs"], ["create", "project"]])
def test_non_tty_and_no_input_usage_error(proj, monkeypatch, argv, capsys):
    no_prompts(monkeypatch, False)
    with pytest.raises(SystemExit) as e:
        cli.main(argv)
    assert e.value.code == 2
    assert "required" in capsys.readouterr().err
    no_prompts(monkeypatch, True)
    with pytest.raises(SystemExit) as e:
        cli.main(["--no-input", *argv])
    assert e.value.code == 2


def test_idea_cancel(proj, monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)

    def eof(p=""):
        raise EOFError

    monkeypatch.setattr(builtins, "input", eof)
    with pytest.raises(SystemExit) as e:
        cli.main(["idea"])
    assert e.value.code == 130


def test_idea_picks_project(repo, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    projects.init_project(repo, "one")
    other = tmp_path / "other"
    other.mkdir()
    import subprocess

    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=other, check=True)
    projects.init_project(other, "two")
    monkeypatch.chdir(tmp_path)
    tty(monkeypatch, "2", "T", "", "", "n", "y")
    assert cli.main(["idea"]) == 0
    assert Board(config_mod.load("two").board_dir).get("T-1").title == "T"


def test_show_retry_done_pick(proj, monkeypatch, capsys):
    b = board(proj)
    b.create("first", "", status="backlog")
    b.create("second", "", status="needs_human")
    tty(monkeypatch, "1")
    assert cli.main(["describe", "ticket"]) == 0
    assert "second" in capsys.readouterr().out  # needs_human tickets are not first for show
    tty(monkeypatch, "1")
    assert cli.main(["retry"]) == 0  # needs_human listed first
    assert b.get("T-2").status != "needs_human"
    tty(monkeypatch, "1")
    assert cli.main(["set", "ticket", "status=done"]) == 0
    assert b.get("T-1").status == "done"


def test_pick_no_tickets(proj, monkeypatch, capsys):
    tty(monkeypatch)
    assert cli.main(["describe", "ticket"]) == 1
    assert "no tickets" in capsys.readouterr().out


def test_move_interactive(proj, monkeypatch):
    board(proj).create("t", "", status="backlog")
    from koi.board import STATUSES

    tty(monkeypatch, "1", str(STATUSES.index("planned") + 1))
    assert cli.main(["set", "ticket"]) == 0
    assert board(proj).get("T-1").status == "planned"
    tty(monkeypatch, str(STATUSES.index("backlog") + 1))
    assert cli.main(["set", "T-1"]) == 0
    assert board(proj).get("T-1").status == "backlog"


def test_logs_pick(proj, monkeypatch, capsys, tmp_path):
    store = Store(proj.db_path)
    wd = tmp_path / "wd"
    (wd / "out").mkdir(parents=True)
    (wd / "out" / "stream.jsonl").write_text("")
    rid = store.add_run("T-1", "planner", "sonnet")
    store.update_run(rid, workdir=str(wd))
    tty(monkeypatch, "1")
    assert cli.main(["logs"]) == 0
    tty(monkeypatch)
    store2 = Store(proj.db_path)
    assert store2.run(rid)["ticket_id"] == "T-1"


def test_project_new_interactive(repo, monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    monkeypatch.setattr(config_mod, "load_global", lambda: config_mod.GlobalConfig(projects_root=str(tmp_path / "pr")))
    tty(monkeypatch, "", "Bad Name!", "cool", "build it", "", "")
    assert cli.main(["create", "project"]) == 0
    pdir = paths.project_dir("cool")
    assert Board(pdir / "board").get("T-1").title == "build it"


def test_create_project_with_a_repo_asks_nothing_without_a_terminal(repo, monkeypatch):
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    monkeypatch.chdir(repo)
    no_prompts(monkeypatch, False)
    assert cli.main(["create", "project", "--repo", ".", "--yes"]) == 0
    assert config_mod.projects()


def test_create_project_with_a_repo_and_no_input(repo, monkeypatch):
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    monkeypatch.chdir(repo)
    no_prompts(monkeypatch, True)
    assert cli.main(["--no-input", "create", "project", "--repo", "."]) == 0
    assert config_mod.projects()


def test_project_add_default_cwd(repo, monkeypatch):
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    monkeypatch.chdir(repo)
    tty(monkeypatch, "2", "", "", "", "n", "", "", "local")
    assert cli.main(["create", "project"]) == 0
    assert config_mod.projects()
