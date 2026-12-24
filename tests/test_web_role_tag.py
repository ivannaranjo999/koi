"""Board card role tag (T-114): one tag, `role · model` while running, else the column's next role."""

from types import SimpleNamespace

from koi.web import api_board
from koi.web.assets import page_source
from koi.workflow import default_workflow


def tk(status, role="auto", **meta):
    return SimpleNamespace(id="T-1", status=status, role=role, origin=status, meta=meta)


def test_running_card_shows_role_and_model_of_the_run():
    run = {"role": "tester", "model": "sonnet"}
    assert api_board.role_tag(tk("testing", "uiux"), run, default_workflow()) == "tester · sonnet"


def test_idle_card_shows_next_role_of_its_column():
    wf = default_workflow()
    assert api_board.role_tag(tk("review"), None, wf) == "reviewer"
    assert api_board.role_tag(tk("testing"), None, wf) == "tester"
    assert api_board.role_tag(tk("backlog"), None, wf) == "planner"
    assert api_board.role_tag(tk("backlog", review="architecture"), None, wf) == "architect"


def test_building_card_uses_the_planners_coding_role_and_done_has_none():
    wf = default_workflow()
    assert api_board.role_tag(tk("in_progress", "uiux"), None, wf) == "uiux"
    assert api_board.role_tag(tk("done"), None, wf) is None


def test_page_renders_only_the_computed_tag_and_collapses_done():
    html = page_source()
    assert "t.role_tag" in html and 't.role && t.role!=="auto"' not in html
    assert "doneOpen" in html
