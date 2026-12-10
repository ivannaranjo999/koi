"""Static checks of the dashboard page (no browser): tab panes really hide."""

import re

from koi.web import server

HTML = (server.STATIC / "index.html").read_text()


def test_hidden_attribute_always_hides_even_with_author_display_rules():
    # `.board{display:grid}` would otherwise beat the `hidden` attribute, so Runs and
    # Project summary rendered under the kanban board (T-048).
    css = HTML[HTML.index("<style>"):HTML.index("</style>")]
    assert "[hidden]{display:none!important}" in css


def test_every_tab_button_has_a_pane_that_the_switcher_hides():
    buttons = re.findall(r'<button[^>]*data-tab="(\w+)"', HTML)
    assert buttons, "tab buttons not found"
    # the switcher sets `hidden` on every pane whose name it lists; the board pane is one of them
    loop = re.search(r'for \(const t of \[([^\]]*)\]\) \$\("#tab-"\+t\)\.hidden', HTML)
    assert loop, "tab switcher loop not found"
    listed = re.findall(r'"(\w+)"', loop.group(1))
    assert sorted(listed) == sorted(buttons)
    for name in buttons:
        assert f'id="tab-{name}"' in HTML, f"no pane for tab {name}"
    for name in ("board", "runs", "summary"):
        assert name in listed


def test_switcher_hides_the_board_pane_when_another_tab_is_chosen():
    # the pane hidden for non-board tabs is the same element that holds the kanban
    assert 'id="tab-board" class="board"' in HTML
    assert '$("#tab-"+t).hidden = (t!==b.dataset.tab)' in HTML


def test_release_tab_shows_the_last_release_decision():
    assert "relDecision" in HTML and "rl.decision.reason" in HTML


def test_custom_stage_gets_own_column_and_count(cfg):
    from koi.board import Board
    from koi.web import server
    from koi.workflow import Stage

    cfg.workflow.stages.insert(1, Stage(id="design", title="Design", kind="agent", roles=["planner"], on_pass="planned"))
    board = Board.for_config(cfg)
    board.ensure()
    t = board.create("x", "## Goal\nx\n", status="backlog")
    board.update(t.id, status="design")
    cols = [c["id"] for c in server.board_columns(cfg)]
    assert cols[:3] == ["backlog", "design", "planned"] and cols[-3:] == ["needs_human", "paused", "done"]
    assert server.project_summary(cfg, {})["counts"]["design"] == 1
