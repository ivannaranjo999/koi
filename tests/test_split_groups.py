"""T-198: split ideas as groups with their progress, in the Split column of the board and in `koi status`."""
import json
import shutil

import pytest

from koi import cli, split_groups  # noqa: F401 - cli first: status loads its commands through it
from koi.board import Board
from koi.store import Store
from koi.views import status
from koi.web import api_board, assets


@pytest.fixture
def board(cfg):
    return Board.for_config(cfg)


def split(board, title, *statuses, **meta):
    """A split ticket with one part per status; returns its id."""
    parent = board.create(title, status="split", **meta)
    for i, s in enumerate(statuses):
        board.create(f"{title} part {i + 1}", status=s, parent=parent.id)
    return parent.id


def test_closest_to_finished_first_and_finished_groups_leave(board):
    none_of_3 = split(board, "none of 3", "planned", "backlog", "review")
    half = split(board, "half", "done", "testing")
    none_of_1 = split(board, "none of 1", "planned")
    most = split(board, "most", "done", "dropped", "in_progress")
    split(board, "finished", "done", "dropped")
    no_parts = split(board, "no parts")
    groups = split_groups.open_groups(board.tickets())
    assert [g.parent.id for g in groups] == [most, half, no_parts, none_of_1, none_of_3]
    assert [g.text for g in groups] == ["2 of 3 done", "1 of 2 done", "no parts found", "0 of 1 done", "0 of 3 done"]


def test_every_text_about_progress_has_the_same_wording(board):
    pid = split(board, "idea", "done", "planned")
    kids = board.children(pid)
    ids = ", ".join(k.id for k in kids)
    assert split_groups.progress_text(kids) == "1 of 2 done"
    assert split_groups.state_text(kids) == "its parts, 1 of 2 done"
    assert board.split_summary(board.get(pid)) == split_groups.summary_text(kids) == f"split into {ids}, 1 of 2 done"
    assert split_groups.sentence(kids) == "Split into smaller tickets (1 of 2 done): it is done when they are."
    assert split_groups.sentence([]) == "Split into smaller tickets (no parts found): it is done when they are."
    empty = board.get(split(board, "no parts"))
    assert board.split_summary(empty) == split_groups.state_text([]) == "split, no parts found"


def test_a_part_that_waits_for_a_person_marks_its_group(board):
    pid = split(board, "idea", "needs_human", "planned", "approve")
    kids = board.children(pid)
    board.update(kids[2].id, gate={"id": "G1", "stage": "approve", "state": "open"})
    row = split_groups.open_groups(board.tickets())[0].row()
    assert row["asking"] == [kids[0].id, kids[2].id]
    assert row["asking_text"] == f"you: {kids[0].id} +1"
    board.update(kids[2].id, status="done", gate=None)
    assert split_groups.open_groups(board.tickets())[0].asking_text == f"you: {kids[0].id}"
    board.update(kids[0].id, status="planned")
    assert split_groups.open_groups(board.tickets())[0].asking_text == ""
    assert row["parts"][0] == {"id": kids[0].id, "title": "idea part 1", "status": "needs_human"}


def test_a_split_part_is_a_group_of_its_own(board):
    outer = split(board, "outer", "done", "split")
    inner = board.children(outer)[1]
    board.create("deep", status="planned", parent=inner.id)
    assert [g.parent.id for g in split_groups.open_groups(board.tickets())] == [outer, inner.id]


def test_the_board_api_sends_groups_and_parents(cfg, board, monkeypatch):
    monkeypatch.setattr(api_board.common, "load_project", lambda name: cfg)
    pid = split(board, "idea", "done", "planned")
    data = api_board.project_detail(cfg.name)
    assert [(g["id"], g["text"], g["done"], g["total"]) for g in data["groups"]] == [(pid, "1 of 2 done", 1, 2)]
    assert [t["parent"] for t in data["tickets"] if t["status"] == "planned"] == [pid]


def test_the_ticket_view_shows_the_sentence_of_the_server(cfg, board, monkeypatch):
    monkeypatch.setattr(api_board.common, "load_project", lambda name: cfg)
    pid = split(board, "idea", "done", "planned")
    kids = board.children(pid)
    assert api_board.ticket_detail(cfg.name, pid)["split_sentence"] == split_groups.sentence(kids)
    assert api_board.ticket_detail(cfg.name, kids[1].id)["split_sentence"] == ""
    script = (assets.JS_DIR / "ticket.js").read_text()
    assert "[t.split_sentence]" in script and "Split into" not in script  # rendered, not built again


def test_status_has_one_line_per_group(cfg, board):
    a = split(board, "Big idea", "done", "needs_human", "needs_human")
    b = split(board, "Other idea", "planned")
    asking = board.children(a)[1].id
    for all_open in (False, True):
        lines = status.render(cfg, Store(cfg.db_path), board, True, all_open).splitlines()
        rows = [ln for ln in lines if " of " in ln and ln.endswith(("-", "+1"))]
        assert len(rows) == 2
        assert rows[0].split() == ["SPLIT", a, "Big", "idea", "1", "of", "3", "done", "!", "you:", asking, "+1"]
        assert rows[1].split() == [b, "Other", "idea", "0", "of", "1", "done", "-"]
        assert sum(ln.split()[:1] == [b] for ln in lines) == 1  # -a does not list it a second time


def test_status_without_split_ideas_has_no_split_row(cfg, board):
    board.create("Alone", status="planned")
    assert "SPLIT" not in status.render(cfg, Store(cfg.db_path), board, True)


# ---------------------------------------------------------------- the column, in Chromium
def _function(name, part):
    text = (assets.JS_DIR / part).read_text()
    start = text.index(f"function {name}(")
    line_end = text.index("\n", start)
    return text[start:line_end if text[line_end - 1] == "}" else text.index("\n}", start) + 2] + "\n"


@pytest.fixture(scope="module")
def page():
    exe = shutil.which("chromium")
    if not exe:
        pytest.skip("chromium not installed")
    api = pytest.importorskip("playwright.sync_api")
    script = "".join([_function("el", "core.js"), _function("ticketNum", "core.js"), _function("mark", "glance.js"),
                      _function("cardTitle", "board.js"), (assets.JS_DIR / "groups.js").read_text()])
    with api.sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=exe, args=["--no-sandbox"])
        p = browser.new_page()
        p.set_content(f"""<!doctype html><style>{assets.css_bundle().decode()}</style><body></body><script>
            const opened = []; function openTicket(name, id){{ opened.push(id); }} function stageLabel(s){{ return s; }}
            {script}</script>""")
        yield p
        browser.close()


GROUPS = [{"id": "T-1", "done": 1, "total": 2, "text": "1 of 2 done", "asking": ["T-3"], "asking_text": "you: T-3",
           "parts": [{"id": "T-2", "title": "a", "status": "done"}, {"id": "T-3", "title": "b", "status": "needs_human"}]},
          {"id": "T-4", "done": 0, "total": 0, "text": "no parts found", "asking": [], "asking_text": "", "parts": []}]


def draw(page, *ids):
    d = {"groups": GROUPS, "tickets": [{"id": i, "title": f"Idea {i}", "status": "split"} for i in ids]}
    return page.evaluate("""d => { opened.length = 0; document.body.replaceChildren(splitColumn("p", "Split", d));
        return shownGroups(d).length > 0; }""", json.loads(json.dumps(d)))


def test_the_column_counts_groups_and_chips_open_their_ticket(page):
    assert draw(page, "T-1", "T-4")
    assert page.locator("h3").text_content() == "Split · 2 groups waiting"
    assert page.locator(".gbar").count() == 1  # nothing to measure without parts
    assert page.locator(".group").first.locator(".tag.warn").text_content() == "! you: T-3"
    assert page.locator(".group").nth(1).locator(".tag.warn").count() == 0
    page.locator(".chip", has_text="T-3").click()
    page.locator(".group button.t").first.click()
    assert page.evaluate("opened") == ["T-3", "T-1"]


def test_a_hidden_parent_hides_its_group(page):
    assert draw(page, "T-4") and page.locator("h3").text_content() == "Split · 1 group waiting"
    assert not draw(page)


def test_the_tag_of_a_part_has_the_colour_of_its_group(page):
    draw(page, "T-1", "T-4")
    page.evaluate("g => colourGroups(document.body, g)", GROUPS)
    tag, bar, other = page.evaluate("""() => { const t = partOfTag({parent:"T-1"}); document.body.append(t);
        const other = partOfTag({parent:"T-4"}); document.body.append(other);
        const edge = e => getComputedStyle(e).boxShadow.match(/rgb[^)]*[)]/)[0];  // the coloured left edge
        return [edge(t), getComputedStyle(document.querySelector(".gbar i")).backgroundColor, edge(other)]; }""")
    assert tag == bar != other and page.locator(".partof").first.text_content() == "part of T-1"
    assert page.evaluate("partOfTag({parent:null})") is None
