"""T-576: which board columns hide when empty, on the real page in Chromium against koi's own web server."""
import shutil

import pytest
import yaml

from koi import config as config_mod
from koi import paths
from koi import workflow as w
from koi.board import Board
from koi.web import api_board
from test_supervisor_web import home, web  # noqa: F401  (fixtures)

ALWAYS = ["backlog", "planned", "in_progress", "review", "ready_to_merge", "done"]


def stages(*ok_ids):
    """The design workflow with its approve stage under other ids, one after the other."""
    out = []
    for s in w.preset("design").stages:
        ids = ok_ids if s.kind == "approve" else [s.id]
        for i, sid in enumerate(ids):
            d = {"id": sid, "title": f"Look {sid}" if s.kind == "approve" else s.title, "kind": s.kind, "roles": s.roles,
                 "on_pass": ok_ids[i + 1] if i + 1 < len(ids) else ok_ids[0] if s.on_pass == "approve" else s.on_pass,
                 "on_fail": s.on_fail}
            out.append(d)
    return out


def use(workflow):
    with paths.project_config("webby").open("a") as f:
        f.write(yaml.safe_dump({"workflow": workflow}))
    return Board.for_config(config_mod.load("webby"))


@pytest.fixture(scope="module")
def chromium():
    exe = shutil.which("chromium")
    if not exe:
        pytest.skip("chromium not installed")
    api = pytest.importorskip("playwright.sync_api")
    with api.sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=exe, args=["--no-sandbox"])
        yield browser
        browser.close()


@pytest.fixture
def show(chromium, web):  # noqa: F811
    pages = []

    def go(width=1280, height=800):
        page = chromium.new_page(viewport={"width": width, "height": height})
        pages.append(page)
        page.goto(web + "/#/board")
        page.wait_for_selector("#tab-board .col[data-st=done]")
        return page

    yield go
    for page in pages:
        page.close()


def columns(page):
    return page.evaluate("[...document.querySelectorAll('#tab-board .col')].map(c => c.dataset.st)")


def redraw(page):
    page.evaluate("renderProject()")


def in_view(page):
    """The stage at the left edge of the board."""
    return page.evaluate("columnInView(document.querySelector('#tab-board')).st")


def test_the_columns_say_the_kind_of_their_stage(cfg):
    cfg.workflow = w.preset("design")
    kinds = {c["id"]: c["kind"] for c in api_board.board_columns(cfg)}
    assert kinds["approve"] == "approve" and kinds["review"] == "agent" and kinds["paused"] == kinds["split"] == ""


@pytest.mark.parametrize("ids", [("approve",), ("signoff", "owner_look")])
def test_an_approve_column_shows_only_with_a_ticket(web, show, ids):  # noqa: F811
    board = use("design" if ids == ("approve",) else stages(*ids))
    page = show()
    assert columns(page) == ALWAYS
    t = board.create("Card", status=ids[-1])
    redraw(page)
    assert columns(page) == ALWAYS[:4] + [ids[-1]] + ALWAYS[4:]
    board.update(t.id, status="ready_to_merge")
    redraw(page)
    assert columns(page) == ALWAYS


def test_the_other_hiding_columns_follow_the_same_rule(web, show):  # noqa: F811
    board = use("design")
    for status in ("split", "needs_human", "paused"):
        board.create(status, status=status)
    assert columns(show()) == ALWAYS[:-1] + ["split", "needs_human", "paused", "done"]


def test_on_a_phone_the_stage_in_view_and_the_picker_stay(web, show):  # noqa: F811
    board = use("design")
    page = show(390, 844)
    page.emulate_media(reduced_motion="reduce")
    options = "[...document.querySelectorAll('#stageSel option')].map(o => o.value)"
    assert page.evaluate(options) == ALWAYS
    page.select_option("#stageSel", "ready_to_merge")
    assert in_view(page) == "ready_to_merge"
    t = board.create("Card", status="approve")
    redraw(page)
    assert "approve" in page.evaluate(options)
    assert in_view(page) == page.input_value("#stageSel") == "ready_to_merge"
    page.select_option("#stageSel", "approve")
    assert in_view(page) == "approve"
    board.update(t.id, status="done")  # the picked column goes: the picker starts again at the first stage
    redraw(page)
    assert page.evaluate(options) == ALWAYS and page.input_value("#stageSel") == "backlog"


def test_a_board_scrolled_sideways_does_not_jump(web, show):  # noqa: F811
    board = use("design")
    for status in ("split", "needs_human", "paused"):  # wide enough that the new column opens left of the view
        board.create(status, status=status)
    page = show(720, 700)
    page.evaluate("document.querySelector('#tab-board').scrollLeft = 10000")
    stage = in_view(page)  # which one depends on the width of the columns
    left = f"document.querySelector('#tab-board .col[data-st={stage}]').getBoundingClientRect().left"
    before = page.evaluate(left)
    board.create("Card", status="approve")
    redraw(page)
    now = columns(page)
    assert now.index("approve") < now.index(stage) and abs(page.evaluate(left) - before) <= 1
