"""Board card role tag (T-114): one tag, `role · model` while running, else the column's next role."""

from types import SimpleNamespace

from koi.web import api_board
from koi.web.assets import page_source
from koi.workflow import default_workflow
from koi.workflow import default_workflow
from workflows import old_roles


def tk(status, role="auto", **meta):
    return SimpleNamespace(id="T-1", status=status, role=role, origin=status, meta=meta)


def test_running_card_shows_role_and_model_of_the_run():
    run = {"role": "tester", "model": "sonnet"}
    assert api_board.role_tag(tk("testing", "uiux"), run, old_roles()) == "tester · sonnet"


def test_idle_card_shows_next_role_of_its_column():
    wf = old_roles()
    assert api_board.role_tag(tk("review"), None, wf) == "reviewer"
    assert api_board.role_tag(tk("testing"), None, wf) == "tester"
    assert api_board.role_tag(tk("backlog"), None, wf) == "planner"
    assert api_board.role_tag(tk("backlog", review="architecture"), None, wf) == "architect"


def test_idle_card_under_the_default_workflow():
    wf = default_workflow()
    tags = [api_board.role_tag(tk(s), None, wf) for s in ("backlog", "planned", "in_progress", "review")]
    assert tags == ["builder", "builder", "builder", "reviewer"]


def test_building_card_uses_the_planners_coding_role_and_done_has_none():
    wf = default_workflow()
    assert api_board.role_tag(tk("in_progress", "uiux"), None, wf) == "uiux"
    assert api_board.role_tag(tk("done"), None, wf) is None


def test_page_renders_only_the_computed_tag():
    html = page_source()
    assert "t.role_tag" in html and 't.role && t.role!=="auto"' not in html
