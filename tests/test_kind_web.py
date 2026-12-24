"""Dashboard ticket kind: idea form, mark-as-bug endpoint and page (T-129)."""
import json

import pytest

from koi.web.assets import page_source

from test_supervisor_web import call, home, web  # noqa: F401  (fixtures)


def _tickets(web):
    return {t["title"]: t for t in json.loads(call(web + "/api/projects/webby")[1])["tickets"]}


def test_idea_endpoint_accepts_kind(web):
    url = web + "/api/projects/webby/ideas"
    assert call(url, {"text": "Crash on save", "kind": "bug"})[0] == 200
    assert call(url, {"text": "Dark mode"})[0] == 200
    assert call(url, {"text": "Tidy", "kind": "chore"})[0] == 200
    got = {k: v["kind"] for k, v in _tickets(web).items()}
    assert got == {"Crash on save": "bug", "Dark mode": "feature", "Tidy": "chore"}


@pytest.mark.parametrize("bad", ["epic", "", 1, None, ["bug"]])
def test_idea_endpoint_rejects_unknown_kind(web, bad):
    status, body = call(web + "/api/projects/webby/ideas", {"text": "x", "kind": bad})
    assert status == 400 and "kind must be" in body


def test_mark_as_bug_endpoint(web):
    from koi.board import Board
    from koi.web.server import load_project

    call(web + "/api/projects/webby/ideas", {"text": "Login fails"})
    tid = next(iter(_tickets(web).values()))["id"]
    url = web + f"/api/projects/webby/tickets/{tid}/kind"
    assert call(url, {"kind": "bug"}, token=None)[0] == 403
    for bad in (None, {}, "urgent", 2):
        assert call(url, {"kind": bad} if bad is not None else {})[0] == 400, bad
    assert call(web + "/api/projects/webby/tickets/T-999/kind", {"kind": "bug"})[0] == 404
    assert call(url, {"kind": "bug"})[0] == 200
    board = Board(load_project("webby").board_dir)
    assert board.get(tid).kind == "bug"
    detail = json.loads(call(web + f"/api/projects/webby/tickets/{tid}")[1])
    assert detail["kind"] == "bug"
    assert "kind: bug" in detail["text"]


def test_page_has_bug_checkbox_and_mark_button(web):
    html = page_source()
    assert 'id="ideaBug"' in html and "It is a bug" in html
    assert "Mark as bug" in html and 'run("kind",{kind:"bug"})' in html


def test_new_project_request_carries_kind(web, home):
    assert call(web + "/api/projects", {"mode": "new", "name": "fresh", "idea": "x", "kind": "bug"})[0] == 200
    assert call(web + "/api/projects", {"mode": "new", "name": "f2", "idea": "x", "kind": "epic"})[0] == 400
    queued = list((home / "state" / "requests").glob("*.json"))
    assert [json.loads(q.read_text())["ticket_kind"] for q in queued] == ["bug"]


def test_new_project_first_ticket_kind(home):
    from koi import projects
    from koi.board import Board
    pdir = projects.new_project("bugp", "Crash on start", kind="bug")
    assert [t.kind for t in Board(pdir / "board").tickets()] == ["bug"]
