"""`koi approve`, `koi answer`, `koi delete todo`, and `koi set|create|delete ticket` (T-609)."""
import json
import shlex
import sys

import pytest

from koi import ci_results, cli, config, deploy_config, gates, needs, rule_proposals, settings, tool_update
from koi.commands import job_cmd
from koi import data_requests as dr, deploys, remote_data, remote_data_config
from koi.board import Board
from koi.datadetect import Candidate
from koi.kai import home, inside, permissions
from koi.store import Store

GOOD = {"scope": "project", "name": "p", "key": "git.work_branch", "value": "koi/dev"}
SECRET = {"scope": "secret_shared", "key": "ANTHROPIC_API_KEY", "value": "x"}
QUESTION = "uiux has questions: Which logo?"


@pytest.fixture
def board(repo, monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    assert cli.main(["init", str(repo), "--name", "p", "--runner", "local", "--yes"]) == 0
    assert cli.main(["-p", "p", "workflow", "preset", "design"]) == 0
    return Board.for_config(config.load("p"))


def koi(*argv):
    return cli.main(["-p", "p", *argv])


def action(aid="A1", **more):
    return {"id": aid, "what": f"Step {aid}", "status": "open", **more}


def with_gate(board, **meta):
    t = board.create("Card", "", status="approve", branch="koi/card", **meta)
    board.update(t.id, gate=gates.new_gate(None, "approve", [], None, "2026-12-23T10:00:00+00:00"))
    return t.id


def held(board, why, **meta):
    t = board.create("Held", "", status="needs_human", **meta)
    board.update(t.id, log=f"needs human: {why}")
    return t.id


def files(board):
    return {p: p.read_bytes() for p in board.root.rglob("*.md")}


# ------------------------------------------------------------------ approve
def test_approve_without_an_item_needs_exactly_one(board, capsys):
    tid = with_gate(board, human_actions=[action(), action("A2", status="resolved")])
    before = files(board)
    capsys.readouterr()
    assert koi("approve", tid) == 1
    err = capsys.readouterr().err
    assert "has 2 open items" in err and f"koi approve {tid} G1" in err and f"koi approve {tid} A1" in err and "A2" not in err
    assert files(board) == before
    assert koi("approve", tid, "A1") == 0 and koi("approve", tid) == 0
    assert board.get(tid).meta["gate"]["state"] == "approved"
    assert koi("approve", tid) == 1 and f"nothing on {tid} waits for your OK" in capsys.readouterr().err


def test_a_question_is_answered_not_approved(board, capsys):
    tid = held(board, QUESTION, human_actions=[action()])
    before = files(board)
    assert koi("approve", tid) == 1
    assert f'koi answer {tid} "your answer"' in capsys.readouterr().err and files(board) == before
    failed = held(board, "builder failed 3 times; last: exit 1")
    assert koi("approve", failed) == 1 and f"koi retry {failed}" in capsys.readouterr().err


def test_an_action_with_a_setting(board, capsys, monkeypatch):
    seen, wrote = [], []
    monkeypatch.setattr(settings, "set_value", lambda *a: wrote.append(a))
    monkeypatch.setattr("koi.prompt.confirm", lambda text, default: seen.append(text) or False)
    t = board.create("Card", "", status="planned", human_actions=[action(setting=GOOD)])
    assert koi("approve", t.id) == 1 and not wrote and "git.work_branch = 'koi/dev' (project p)" in seen[0]
    assert koi("delete", "todo", t.id, "A1") == 0 and not wrote  # done by hand
    assert board.get(t.id).human_actions[0]["status"] == "resolved"
    t = board.create("Card", "", status="planned", human_actions=[action(setting=GOOD)])
    assert koi("approve", t.id, "-y") == 0 and wrote == [("project", "p", "git.work_branch", "koi/dev")]
    t = board.create("Card", "", status="planned", human_actions=[action(setting=SECRET)])
    capsys.readouterr()
    assert koi("approve", t.id, "-y") == 1 and len(wrote) == 1
    assert f"koi delete todo {t.id} A1" in capsys.readouterr().err


@pytest.mark.parametrize("argv, code", [(["approve", "DATA"], 2), (["approve", "RULES"], 2), (["approve", "DEPLOY"], 1),
                                        (["approve", "TOOLS"], 1), (["approve", "TESTS"], 1), (["delete", "todo", "DEPLOY"], 2)])
def test_a_pseudo_ticket_without_an_item(board, capsys, argv, code):
    try:
        got = koi(*argv)
    except SystemExit as e:
        got = e.code
    assert got == code and capsys.readouterr().err


# ------------------------------------------------------------------ answer
def test_answer_a_held_ticket_is_a_retry_with_a_note(board, capsys, monkeypatch):
    tid = held(board, QUESTION, return_to="in_progress")
    assert koi("answer", tid) == 1 and "missing answer" in capsys.readouterr().err
    assert koi("answer", tid, "the", "blue one", "-p", "p") == 0
    t = board.get(tid)
    assert t.status == "in_progress" and "human note: the blue one" in t.text()
    before = files(board)
    assert koi("answer", tid, "again") == 1 and "does not wait for an answer" in capsys.readouterr().err
    assert files(board) == before
    other = held(board, "builder failed 3 times")
    monkeypatch.setattr("koi.prompt.interactive", lambda args=None: True)
    monkeypatch.setattr("koi.prompt.ask", lambda *a, **k: "try the old API")
    assert koi("answer", other) == 0 and "try the old API" in board.get(other).text()


def test_a_merged_ticket_is_not_built_again_by_an_answer(board, capsys):
    blocking = held(board, "blocking human action open: Step A1", return_to="done", human_actions=[action(blocking=True)])
    nothing = held(board, "blocking human action open: x", return_to="done")
    for tid, command in ((blocking, f"koi approve {blocking} A1"), (nothing, f"koi set {nothing} status=done")):
        before = files(board)
        assert koi("answer", tid, "x") == 1 and command in capsys.readouterr().err
        assert files(board) == before
        assert koi(*shlex.split(command)[1:]) == 0 and board.get(tid).status == "done"


# ------------------------------------------------------------------ set, create, delete
@pytest.mark.parametrize("bad, code", [
    ("priority=9", 2), ("kind=epic", 2), ("status=bogus", 2), ("colour=red", 2), ("title=", 2), ("bug", 2), ("priority=2", 2),
    ("without=T-1", 1), ("without=T-99", 1), ("status=dropped", 1)])
def test_one_bad_pair_changes_nothing(board, capsys, bad, code):
    board.create("Other", "")
    t = board.create("Card", "", status="planned")
    before = files(board)
    capsys.readouterr()
    try:
        got = koi("set", t.id, "title=New", "priority=1", bad)
    except SystemExit as e:
        got = e.code
    err = capsys.readouterr().err
    assert got == code and files(board) == before
    if bad == "status=dropped":
        assert f"koi delete {t.id}" in err


def test_set_changes_everything_at_once(board):
    a, b = board.create("A", ""), board.create("B", "")
    t = board.create("Card", "", status="planned", depends_on=[a.id, b.id])
    assert koi("set", "-p", "p", "ticket", t.id, "title=A = B", "priority=1", "kind=chore", f"without={a.id},{b.id},{a.id}", "status=backlog") == 0
    t = board.get(t.id)
    assert (t.title, t.priority, t.kind, t.depends_on, t.status) == ("A = B", 1, "chore", [], "backlog")


def test_create_ticket_is_idea(board, capsys):
    assert koi("create", "ticket", "Dark", "mode", "-P", "2", "--bug") == 0
    [t] = board.tickets()
    assert (t.title, t.priority, t.kind) == ("Dark mode", 2, "bug")
    for argv, why in ((["create", "T-3"], "a new ticket gets its id from koi"), (["create", "ticket"], "usage: koi create ticket"),
                      (["create", "ticket", "--ready"], "usage: koi create ticket")):
        with pytest.raises(SystemExit) as e:
            koi(*argv)
        assert e.value.code == 2 and why in capsys.readouterr().err
    assert len(board.tickets()) == 1


def test_delete_dry_run_changes_nothing(board, capsys):
    p = board.create("Parent", "", status="split")
    k = board.create("Part", "", status="planned", parent=p.id)
    w = board.create("Waits", "", status="planned", depends_on=[p.id])
    before = files(board)
    capsys.readouterr()
    assert koi("delete", p.id, "--dry-run") == 0
    out = capsys.readouterr().out
    assert f"would drop {p.id}; it has open parts ({k.id}): --parts" in out and f"{w.id} would depend" in out
    assert koi("delete", "ticket", p.id, "--dry-run", "--parts") == 0 and f"would drop {p.id}, {k.id};" in capsys.readouterr().out
    assert files(board) == before
    assert koi("delete", p.id, "-r", "no", "--no-parts") == 0 and board.get(p.id).status == "dropped"
    assert koi("delete", p.id, "--dry-run") == 1 and "dropped already" in capsys.readouterr().err
    assert koi("set", p.id, "status=backlog") == 0 and board.get(p.id).status == "split"


# ------------------------------------------------------------------ every command of `koi get todo` can be pasted
def test_every_command_of_the_list_works(board, repo, capsys, monkeypatch):
    cfg = config.load("p")
    cfg.deploy = deploy_config.parse({"dev": {"run": "true"}})
    cfg.remote_data = remote_data_config.parse({"stats": {"run": "true"}})
    monkeypatch.setattr(config, "find_project", lambda name=None: cfg)
    store = Store(cfg.db_path)
    (repo / "data").mkdir()
    (repo / "extra").mkdir()
    dr.save_proposal(cfg, store, [Candidate("data", "folder", 2048, "app.py:3")])
    dr.add_requests(cfg, store, "T-9", "tester", dr.measure(cfg.repo, [{"path": "extra", "why": "x"}]), "2026-12-23")
    rule_proposals.record(cfg, store, "T-9", "reviewer", [{"name": "one-text", "text": "One text.", "why": "x"}])
    at = "2026-12-23T10:00:00+00:00"
    failure = {"result": "exit code 3", "output": "boom", "finished": at}
    deploys.save(store, "dev", {"state": "failed", "open": True, "started": at, "sha": "abc", "tag": "", **failure})
    remote_data.save(store, "stats", {"state": "failed", "open": True, "started": at, "failure": failure, **failure})
    monkeypatch.setattr(tool_update, "failures", lambda cfg: [{"id": "update", "what": "x", "how": "koi job run tool_update"}])
    monkeypatch.setattr(ci_results, "item", lambda store: {"id": ci_results.ITEM, "what": "x", "why": "y", "how": "z"})
    with_gate(board)
    held(board, QUESTION)
    held(board, "builder failed 3 times")
    gone = board.create("Gone", "", status="dropped")
    board.create("Waits", "", status="planned", depends_on=[gone.id])
    for setting in (None, GOOD, SECRET):
        board.create("Acts", "", status="planned", human_actions=[action(setting=setting)])
    jobs = []
    monkeypatch.setattr(job_cmd, "cmd_jobs", lambda a: jobs.append((a.action, a.name)) or 0)
    monkeypatch.setattr("koi.prompt.confirm", lambda *a, **k: True)
    capsys.readouterr()
    assert koi("get", "todo", "-o", "json") == 0
    rows = json.loads(capsys.readouterr().out)
    assert {r["kind"] for r in rows} == {"gate", "hold", "dropped", "action", "deploy", "tools", "data", "fetch", "tests", "rule"}
    for r in rows:
        for part in r["command"].split(" && "):
            assert koi(*shlex.split(part)[1:]) == 0, (part, capsys.readouterr().err)
    assert sorted(jobs) == [("run", "data-stats"), ("run", "deploy-dev"), ("run", "tool_update")]
    left = needs.items(cfg, store, board.tickets())
    assert {n.kind for n in left} == {"deploy", "tools", "fetch", "tests"}  # these end when the job or the tests pass


# ------------------------------------------------------------------ kAI
def test_kai_can_run_them_but_never_without_a_question(board):
    rules = " ".join(permissions.allow_rules(["p"]))
    for argv in (["approve", "T-1"], ["answer", "T-1", "x"], ["set", "T-1", "status=done"], ["delete", "T-1"],
                 ["delete", "todo", "T-1", "A1"], ["create", "ticket", "x"]):
        assert inside.works_here(cli.parse(argv)) and f"koi {argv[0]}" not in rules and f"koi -p p {argv[0]}" not in rules
    brief = " ".join(home.BRIEF.read_text().split())
    assert "only the human gives the OK" in brief and "only after their clear yes" in brief
