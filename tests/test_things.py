"""The verb table (`koi.things`): one entry makes a command with help and kAI's rules (T-606)."""
import builtins
import json
import shlex
import sqlite3
import sys

import pytest
import yaml

from koi import cli, config as config_mod, paths, projects
from koi.board import Board
from koi.commands import cli_help
from koi.kai import inside, permissions
from koi.store import Store
from koi.things import table, work

SECRET = "sk-very-secret-value"


@pytest.fixture
def proj(repo, monkeypatch):
    """A project with tickets T-1 to T-3, runs, a decision, a queue snapshot and a secret; nobody can be asked."""
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    monkeypatch.setattr(builtins, "input", lambda p="": pytest.fail("prompted"))
    projects.init_project(repo, "demo")
    monkeypatch.chdir(repo)
    cfg = config_mod.load("demo")
    board, store = Board.for_config(cfg), Store(cfg.db_path)
    board.create("Ponds", "## Goal\nFish\n", status="split")
    board.create("Bug", "", status="planned", kind="bug", priority=1)
    board.create("Größe", "## Goal\nPart\n", status="backlog", parent="T-1")
    for tid, role in (("T-3", "builder"), ("T-2", "builder"), ("T-3", "reviewer")):
        store.update_run(store.add_run(tid, role, "sonnet"), status="finished", outcome="success", cost_usd=0.4)
    store.decision("start", "go", "ready", "T-3")
    store.set("queue", json.dumps({"next": [{"rank": 1, "id": "T-2"}]}))
    paths.secrets_env().parent.mkdir(parents=True, exist_ok=True)
    paths.secrets_env().write_text(f"ANTHROPIC_API_KEY={SECRET}\n")
    return cfg


def koi(capsys, *argv, code=0) -> str:
    capsys.readouterr()
    assert cli.main(["--no-input", *argv]) == code
    return capsys.readouterr().out


def refused(capsys, *argv) -> str:
    capsys.readouterr()
    with pytest.raises(SystemExit) as e:
        cli.main(list(argv))
    out, err = capsys.readouterr()
    assert e.value.code == 2 and out == ""
    return err


# ------------------------------------------------------------------ the words
def test_every_word_of_a_thing_means_the_same(proj, capsys):
    want = koi(capsys, "get", "tickets")
    assert "T-2" in want and "T-3" in want
    for word in ("ticket", "t"):
        assert koi(capsys, "get", word) == want
    card = koi(capsys, "get", "T-3")
    assert card.startswith("T-3  Größe") and "all of it: koi describe T-3" in card
    for argv in (["get", "3"], ["get", "t3"], ["get", "ticket", "T-3"], ["get", "tickets", "3"]):
        assert koi(capsys, *argv) == card
    whole = koi(capsys, "describe", "T-3")
    assert whole.startswith("T-3  = koi is stopped") and whole.index("koi is stopped") < whole.index("## Goal")
    assert koi(capsys, "describe", "t", "3") == koi(capsys, "describe", "3") == whole


def test_options_may_stand_before_the_thing(proj, capsys):
    want = koi(capsys, "get", "tickets", "-o", "id", "-s", "planned")
    assert want == "T-2\n"
    for argv in (["get", "-o", "id", "-s", "planned", "t"], ["get", "-s", "planned", "tickets", "-o", "id", "-p", "demo"],
                 ["-p", "demo", "get", "-p", "demo", "t", "-s", "planned", "-o", "id"], ["get", "--status=planned", "t", "-oid"]):
        assert koi(capsys, *argv) == want, argv
    assert koi(capsys, "describe", "-n", "3", "T-2") == koi(capsys, "describe", "T-2", "-n", "3")


def test_project_after_the_verb_is_used(proj, capsys, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert cli.parse(["-p", "a", "get", "t"]).project == "a" and cli.parse(["-p", "a", "get", "t", "-p", "b"]).project == "b"
    assert koi(capsys, "get", "t", "-p", "demo", "-o", "id") == "T-2\nT-3\nT-1\n"


@pytest.mark.parametrize("argv", [["idea", "get", "tickets"], ["-p", "get", "status"], ["status"], [], ["get"], ["get", "-h"], ["get", "--", "t"]])
def test_other_commands_stay_as_typed(argv):
    from koi.things.parse import rewrite

    assert rewrite(argv, cli._build_parser(), cli._SUBS) == argv


# ------------------------------------------------------------------ answers
def test_a_verb_alone_lists_its_things(proj, capsys):
    out = koi(capsys, "get")
    for thing in table.with_verb("get"):
        assert f"  {thing.plural}, " in out and thing.help in out
    with pytest.raises(SystemExit) as e:
        cli.main(["get", "-h"])
    assert e.value.code == 0 and capsys.readouterr().out == out
    assert "runs" not in koi(capsys, "describe")


def test_a_wrong_pair_and_a_typo_get_one_line(capsys):
    assert refused(capsys, "describe", "runs") == "koi: 'describe' does not work for a run; use: koi get runs\n"
    err = refused(capsys, "get", "tikets")
    assert "no thing called 'tikets', did you mean: koi get tickets" in err and err.count("\n") == 1
    err = refused(capsys, "get", "xyzzy")
    assert "did you mean" not in err and "koi get lists the things" in err
    assert "did you mean: koi status" in refused(capsys, "stauts")


@pytest.mark.parametrize("argv", [["ls"], ["show", "T-3"], ["why", "T-3"], ["logs", "--list"]])
def test_a_replaced_command_is_an_unknown_word(argv, capsys):
    err = refused(capsys, *argv)
    assert ("invalid choice" in err or "unrecognized arguments" in err) and "koi get" not in err and "did you mean" not in err


def test_a_filter_with_one_ticket_and_ids_of_the_queue_are_usage_errors(proj, capsys):
    assert "a filter is for the list" in refused(capsys, "get", "T-3", "--bug")
    assert "--queue has no list of ids" in refused(capsys, "get", "t", "--queue", "-o", "id")
    assert "invalid choice" in refused(capsys, "get", "t", "-o", "xml")


# ------------------------------------------------------------------ -o
def test_output_formats(proj, capsys):
    rows = json.loads(koi(capsys, "get", "tickets", "-o", "json"))
    assert [set(r) for r in rows] == [{"id", "status", "priority", "kind", "title", "parent", "note"}] * 3
    assert (rows[0]["id"], rows[0]["note"], rows[1]["parent"]) == ("T-2", "next #1", "T-1")
    text = koi(capsys, "get", "tickets", "-o", "yaml")
    assert yaml.safe_load(text) == rows and "Größe" in text
    assert koi(capsys, "get", "tickets", "-o", "id").split() == [r["id"] for r in rows]
    assert json.loads(koi(capsys, "get", "T-3", "-o", "json")) == rows[1] and koi(capsys, "get", "3", "-o", "id") == "T-3\n"
    assert koi(capsys, "get", "tickets", "-s", "done", "-o", "id") == ""
    assert json.loads(koi(capsys, "get", "tickets", "--queue", "-o", "json"))["next"][0]["id"] == "T-2"


def test_runs(proj, capsys):
    assert [ln.split()[0] for ln in koi(capsys, "get", "runs").splitlines()] == ["RUN", "3", "2", "1"]
    assert koi(capsys, "get", "runs", "3", "-n", "1", "-o", "id") == "3\n"
    row = json.loads(koi(capsys, "get", "run", "T-2", "-o", "json"))[0]
    assert (row["id"], row["ticket"], row["role"], row["outcome"], row["cost_usd"]) == (2, "T-2", "builder", "success", 0.4)
    assert "T" in row["started_at"]


# ------------------------------------------------------------------ the table
def test_the_words_of_the_table_are_unique():
    words = [w for t in table.things() for w in t.words]
    assert len(words) == len(set(words)) and not [w for w in words if table.is_ticket_id(w)]
    for thing in table.things():
        assert thing.verbs and set(thing.verbs) <= set(table.VERBS)
        assert all(e.examples for e in thing.verbs.values()), thing.name
        for verb, entry in thing.verbs.items():
            for example in entry.examples:
                args = cli.parse(shlex.split(example)[1:])
                assert (args.cmd, args.thing) == (verb, thing.name), example


def _state() -> dict:
    """Every file of koi's home; a database by its rows, because reading may touch the file."""
    out = {}
    for p in sorted(paths.home().rglob("*")):
        if p.is_file() and not p.name.endswith(("-wal", "-shm", "-journal")):
            if p.suffix == ".db":
                con = sqlite3.connect(p)
                out[p] = list(con.iterdump())
                con.close()
            else:
                out[p] = p.read_bytes()
    return out


@pytest.mark.parametrize("command", [x for t in table.things() for v in table.READ_VERBS if v in t.verbs for x in t.verbs[v].examples])
def test_get_and_describe_only_read(proj, capsys, monkeypatch, command):
    """kAI runs them without a question: nothing changes, nobody is asked and no secret is printed."""
    cli.main(["get", "tickets"])  # writes the README of ~/.koi once, as any command does
    before = _state()
    assert any(p.suffix == ".db" for p in before)
    monkeypatch.setenv("KOI_KAI", "1")
    monkeypatch.setenv("ANTHROPIC_API_KEY", SECRET)
    capsys.readouterr()
    assert cli.main(shlex.split(command)[1:]) == 0
    out, err = capsys.readouterr()
    assert SECRET not in out + err and _state() == before


def test_a_new_thing_needs_one_entry(proj, capsys, monkeypatch):
    fish = table.Thing("fish", "fishes", "The fish in the pond", short=("f",), verbs={
        "get": table.Entry("List the fish.", "fake_fish:show", examples=("koi get fishes",)),
        "create": table.Entry("Add a fish.", "fake_fish:show", examples=("koi create fish",), in_kai=False,
                              args=lambda s: s.add_argument("name"))})
    seen = []
    monkeypatch.setitem(sys.modules, "fake_fish", type("M", (), {"show": staticmethod(lambda a: seen.append((a.cmd, a.thing)) or 0)}))
    assert "create" not in table.verbs()
    monkeypatch.setattr(work, "THINGS", (*work.THINGS, fish))
    assert "The fish in the pond" in koi(capsys, "get")
    koi(capsys, "get", "f")
    koi(capsys, "create", "fish", "Koi")
    assert seen == [("get", "fish"), ("create", "fish")]
    assert "\n  create " in cli_help.top_help() and "create" in cli_help.command_names()
    assert refused(capsys, "create", "T-3") == "koi: 'create' does not work for a ticket; use: koi get tickets, koi describe ticket\n"
    assert inside.works_here(cli.parse(["get", "fish"])) and not inside.works_here(cli.parse(["create", "fish", "x"]))
    rules = permissions.allow_rules(["demo"])
    assert "Bash(koi get:*)" in rules and not [r for r in rules if "create" in r]


def test_kai_may_look_at_everything_and_nothing_else_is_new():
    rules = permissions.allow_rules(["demo"])
    for verb in table.READ_VERBS:
        assert f"Bash(koi {verb}:*)" in rules and f"Bash(koi -p demo {verb}:*)" in rules
    assert not [r for r in rules for v in set(table.VERBS) - {"get", "describe"} if r.startswith((f"Bash(koi {v}", f"Bash(koi -p demo {v}"))]
    assert set(permissions.READ_COMMANDS) - set(table.READ_VERBS) == {
        "status", "show release", "show summary", "logs", "todo ls", "todo show", "workflow show", "role show", "config ls",
        "config get", "config path", "rule ls", "skill ls", "usage", "cost", "models"}
