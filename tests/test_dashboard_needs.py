"""Dashboard "Needs you" panel (T-105): open human actions, blocking first, and the resolve endpoint."""

from koi.web.assets import page_source
import json
import re

from koi import config as config_mod
from koi.board import Board
from koi.web import server
from test_supervisor_web import call, home, web  # noqa: F401  (fixtures)

HTML = page_source()
ACTIONS = "/api/actions"


def seed(tmp_home_name="webby"):
    cfg = config_mod.load(tmp_home_name)
    board = Board.for_config(cfg)
    board.ensure()
    return board


def add_ticket(board, actions):
    t = board.create("Feature", "## Goal\nx\n", status="needs_human")
    board.update(t.id, log="seeded", human_actions=actions)
    return t.id


def get_actions(web):
    status, text = call(web + ACTIONS)
    assert status == 200, text
    return json.loads(text)["actions"]


def resolve(web, ticket, action, body=None, token="tok"):
    status, text = call(f"{web}/api/actions/{ticket}/{action}/resolve", {"project": "webby"} if body is None else body,
                        token=token)
    return status, json.loads(text)


def test_empty_when_no_open_actions(web):
    assert get_actions(web) == []
    assert not re.search(r'id="needs"[^>]*\shidden', HTML), "Home always shows the panel (lily-pad empty state)"
    assert "Nothing needs you" in HTML and "lilyPad()" in HTML


def test_blocking_first_and_resolved_ones_are_left_out(web):
    board = seed()
    tid = add_ticket(board, [
        {"id": "A1", "what": "Look at the logo", "why": "", "how": "", "blocking": False, "status": "open"},
        {"id": "A2", "what": "Add the key", "why": "deploy", "how": "edit .env", "blocking": True, "status": "open"},
        {"id": "A3", "what": "Done already", "blocking": True, "status": "resolved"},
    ])
    acts = get_actions(web)
    assert [(a["id"], a["blocking"]) for a in acts] == [("A2", True), ("A1", False)]
    assert all(a["project"] == "webby" and a["ticket"] == tid for a in acts)


def test_resolve_needs_token_and_project(web):
    board = seed()
    tid = add_ticket(board, [{"id": "A1", "what": "x", "blocking": True, "status": "open"}])
    assert resolve(web, tid, "A1", token="wrong")[0] == 403
    assert resolve(web, tid, "A1", body={})[0] == 400
    assert resolve(web, tid, "A1", body={"project": "nope"})[0] == 404
    assert get_actions(web)[0]["id"] == "A1"  # nothing changed


def test_resolve_marks_done_and_list_refreshes(web):
    board = seed()
    tid = add_ticket(board, [
        {"id": "A1", "what": "Add the key", "blocking": True, "status": "open"},
        {"id": "A2", "what": "Check logo", "blocking": False, "status": "open"},
    ])
    status, d = resolve(web, tid, "a1")  # ids are case-insensitive
    assert status == 200 and d["ok"] and "A1 resolved" in d["message"]
    assert [a["id"] for a in get_actions(web)] == ["A2"]
    assert board.get(tid).status == "needs_human"  # no return_to here, so the status is left alone


def test_resolve_unknown_ticket_or_action_is_404(web):
    board = seed()
    tid = add_ticket(board, [{"id": "A1", "what": "x", "status": "open"}])
    assert resolve(web, tid, "A9")[0] == 404
    assert resolve(web, "T-999", "A1")[0] == 404


def test_panel_markup_and_agent_text_only_as_text_nodes():
    assert 'id="needs"' in HTML and 'aria-labelledby="needs-h"' in HTML
    start = HTML.index("function renderNeeds(")
    block = HTML[start:HTML.index("function copyText(")]
    assert "innerHTML" not in block and "insertAdjacentHTML" not in block
    assert '"Mark done"' in block and "/resolve`" in block
    # the copy helper and the ticket link get the same treatment
    assert "innerHTML" not in HTML[HTML.index("function copyText("):HTML.index("function copyText(") + 300]


def test_agent_text_is_returned_as_plain_json_strings(web):
    board = seed()
    evil = '<img src=x onerror="alert(1)"> & <b>x</b>'
    add_ticket(board, [{"id": "A1", "what": evil, "why": evil, "how": evil, "blocking": True, "status": "open"}])
    a = get_actions(web)[0]
    assert a["what"] == evil and a["how"] == evil
    assert re.search(r"<script", json.dumps(get_actions(web))) is None
