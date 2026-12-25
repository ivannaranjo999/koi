"""Needs you says what each item blocks (T-188): the impact, its order, and the places that show it."""
import json

import pytest

from koi import cli, config, needs, ops
from koi.board import Board
from koi.need_impact import Impact
from koi.store import Store
from koi.web.assets import page_source
from test_supervisor_web import call, home, web  # noqa: F401  (fixtures)

OPTIONAL = {"id": "A1", "what": "Look at the logo", "blocking": False, "status": "open"}
BLOCKING = {"id": "A2", "what": "Add the key", "blocking": True, "status": "open"}


@pytest.fixture
def ctx(web):  # noqa: F811
    cfg = config.load("webby")
    cfg.git.release = "auto"
    board = Board.for_config(cfg)
    board.ensure()
    return cfg, Store(cfg.db_path), board, web


def held(board, title="Held", **meta):
    t = board.create(title, status="needs_human")
    board.update(t.id, log="programmer: needs human: conflicts in a.py", **meta)
    return t.id


def items(ctx):
    cfg, store, board, _ = ctx
    return {(n.ticket, n.id): n for n in needs.items(cfg, store, board.tickets())}


def waits_for(store, *ids, action="wait"):
    store.set("release_last_decision", json.dumps({"at": "x", "action": action, "reason": "r", "waits_for": ids}))


def test_dependents_and_split_parent(ctx):
    board = ctx[2]
    parent = board.create("Idea", status="split").id
    tid = held(board, parent=parent)
    direct = board.create("Next", depends_on=[tid]).id
    later = board.create("After that", depends_on=[direct]).id
    after_parent = board.create("Needs the whole idea", depends_on=[parent]).id
    closed = board.create("Closed", depends_on=[tid]).id
    board.update(closed, status="done")
    i = items(ctx)[tid, ""].impact
    assert i.tickets == (direct, later, after_parent) and i.parents == (parent,) and i.rank == 0
    assert i.text == f"blocks {direct}, {later}, {after_parent}, parent {parent}"


def test_parent_that_is_not_split_does_not_wait(ctx):
    board = ctx[2]
    tid = held(board, parent=board.create("Done idea", status="done").id)
    assert items(ctx)[tid, ""].impact.text == "blocks only this ticket"


@pytest.mark.parametrize("named_by", ["held", "partner"])
def test_ships_with_partner_waits(ctx, named_by):
    board = ctx[2]
    tid, partner = held(board), board.create("Partner").id
    board.update(tid if named_by == "held" else partner, ships_with=[partner if named_by == "held" else tid])
    assert items(ctx)[tid, ""].impact.tickets == (partner,)


def test_a_dependency_cycle_ends(ctx):
    board = ctx[2]
    tid = held(board)
    other = board.create("Other", depends_on=[tid]).id
    board.update(tid, depends_on=[other])
    assert items(ctx)[tid, ""].impact.tickets == (other,)


def test_what_does_not_wait_blocks_nothing(ctx):
    board = ctx[2]
    tid = board.create("Done", status="done").id
    board.update(tid, human_actions=[OPTIONAL, BLOCKING])
    board.create("Next", depends_on=[tid])
    asked = board.create("Asked").id
    board.update(asked, questions=[{"id": "Q1", "text": "Blue?", "kind": "go", "default": "yes", "status": "open"}])
    got = {k: n.impact.text for k, n in items(ctx).items()}
    assert got == {(tid, "A1"): "blocks nothing: optional", (tid, "A2"): "blocks nothing: its ticket is closed",
                   (asked, "Q1"): "blocks nothing: koi goes on with the default"}


def test_release(ctx):
    cfg, store, board, _ = ctx
    tid = held(board)
    waits_for(store, tid)
    assert items(ctx)[tid, ""].impact.text == "blocks the next release"
    child = board.create("Child", depends_on=[tid]).id
    waits_for(store, child)  # through another ticket
    assert items(ctx)[tid, ""].impact.text == f"blocks {child}, the next release"
    waits_for(store, child, action="release")
    assert not items(ctx)[tid, ""].impact.release
    waits_for(store, child)
    cfg.git.release = "manual"
    assert not items(ctx)[tid, ""].impact.release
    cfg.git.release = "auto"
    for broken in ("{", "[]", '{"action": "wait"}'):  # the last one: stored by an older koi
        store.set("release_last_decision", broken)
        assert not items(ctx)[tid, ""].impact.release


def test_long_lists_are_cut(ctx):
    board = ctx[2]
    tid = held(board)
    ids = [board.create(f"N{i}", depends_on=[tid]).id for i in range(8)]
    i = items(ctx)[tid, ""].impact
    assert i.short == ", ".join(ids[:3]) + ", 5 more" and i.text == "blocks " + ", ".join(ids[:6]) + ", 2 more"
    assert len(i.tickets) == 8


def test_order_most_blocking_first_everywhere(ctx, capsys):
    cfg, store, board, url = ctx
    done = board.create("Done", status="done").id
    board.update(done, human_actions=[OPTIONAL])
    alone, blocker = held(board, "Alone"), held(board, "Blocker")
    dep = board.create("Next", depends_on=[blocker]).id
    order = [blocker, alone, done]
    assert [n.ticket for n in needs.items(cfg, store, board.tickets())] == order
    assert cli.main(["-p", "webby", "todo", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert [r["ticket"] for r in rows] == order
    assert rows[0]["blocks"] == f"blocks {dep}" and rows[0]["blocks_tickets"] == [dep]
    assert rows[0]["blocks_release"] is False and rows[0]["todo"].startswith("retry")
    text = ops.status_text(cfg, store, board, running=True)
    assert f"! {blocker} " in text and f"  blocks {dep}" in text
    assert text.index(f"! {done} A1 ") < text.index("  blocks nothing: optional")
    assert cli.main(["-p", "webby", "todo"]) == 0
    out = capsys.readouterr().out
    assert "BLOCKS" in out and out.index(dep) < out.index("this ticket") < out.index("nothing")
    assert cli.main(["-p", "webby", "status"]) == 0
    out = capsys.readouterr().out
    assert out.index(f"blocks {dep}") < out.index("blocks itself") < out.index("blocks nothing")
    assert cli.main(["-p", "webby", "todo", "-v"]) == 0
    out = capsys.readouterr().out
    assert "nothing: optional" in out and "To do:" in out
    holds = json.loads(call(url + "/api/gates")[1])["holds"]
    assert [(h["ticket"], h["rank"], h["blocks_line"].split(". To do: ")[0]) for h in holds] == [
        (blocker, 0, f"Blocks {dep}"), (alone, 1, "Blocks only this ticket")]
    action, = json.loads(call(url + "/api/actions")[1])["actions"]
    assert action["rank"] == 2 and action["blocks_line"] == "Blocks nothing: optional. To do: do the step, then mark it done."


def test_rows_stay_when_the_impact_cannot_be_worked_out(ctx, monkeypatch):
    board, url = ctx[2], ctx[3]
    board.update(board.create("Asked").id, human_actions=[OPTIONAL],
                 questions=[{"id": "Q1", "text": "Blue?", "default": "yes", "status": "open"}])

    def broken(*_):
        raise ValueError("broken")
    monkeypatch.setattr("koi.needs.Impacts", broken)
    for view in ("questions", "actions"):
        row, = json.loads(call(f"{url}/api/{view}")[1])[view]
        assert row["blocks_line"] == "" and row["rank"] == 1


@pytest.mark.parametrize("impact,brief,detail", [
    (Impact("T-1", ("T-2",), ("T-3", "T-4"), True), "blocks release +3", "T-2, parent T-3, parent T-4, the next release"),
    (Impact("T-1", ("T-2", "T-5"), ("T-3",)), "blocks T-2 +2", "T-2, T-5, parent T-3"),
    (Impact("T-1", (), ("T-3",)), "blocks T-3", "parent T-3"),
    (Impact("T-1", release=True), "blocks release", "the next release"),
    (Impact("T-1"), "blocks itself", "only this ticket"),
    (Impact(why_not="optional"), "blocks nothing", "nothing: optional")])
def test_wordings(impact, brief, detail):
    assert (impact.brief, impact.detail, impact.text) == (brief, detail, f"blocks {detail}")


def test_questions_api_ranks(ctx):
    board, url = ctx[2], ctx[3]
    q = {"id": "Q1", "text": "Blue?", "default": "yes", "status": "open"}
    board.update(board.create("Goes on").id, questions=[{**q, "kind": "go"}])
    waits = board.create("Waits", status="needs_human").id
    board.update(waits, questions=[{**q, "kind": "wait"}])
    rows = json.loads(call(url + "/api/questions")[1])["questions"]
    assert [(r["ticket"], r["rank"]) for r in rows][0] == (waits, 1) and rows[1]["rank"] == 2


@pytest.mark.parametrize("command,reason,want", [
    ("koi done T-1", "x", "mark it done"), ("koi config set a.b 2 && koi retry T-1", "x", "raise the limit"),
    ("koi retry T-1 --to in_progress", "x", "built again"), ("koi retry T-1", "uiux has questions: a", "answer the agents"),
    ("koi retry T-1", "exit 1", "retry; add a note")])
def test_todo_of_a_hold(command, reason, want):
    assert want in needs.todo(needs.Need("hold", "T-1", "", "", command, raw={"reason": reason}))


def test_every_other_kind_has_a_todo():
    for kind in ("gate", "action", "question", "deploy", "tools", "data", "fetch", "rule"):
        assert needs.todo(needs.Need(kind, "X", "", "", ""))


def test_page_puts_what_blocks_nothing_last():
    page = page_source()
    at = [page.index(f'id="{i}"') for i in ("gatesList", "holdsList", "questionsList", "needsList",
                                            "questionsLaterList", "deploysList", "needsLaterList", "healthList")]
    assert at == sorted(at)
    assert page.count("blocksLine(") >= 9  # its definition and every kind of card
