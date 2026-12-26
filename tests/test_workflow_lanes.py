"""One column-name system (workflow.LANES) of the board and `koi status` (T-110)."""
from koi import config, ops, workflow as w
from koi.board import Board
from koi.store import Store
from koi.web import api_board
from test_supervisor_web import home, web  # noqa: F401  (fixtures)

def test_board_column_labels_follow_the_lanes(web, home):
    cfg = config.load("webby")
    board = Board.for_config(cfg)
    ids = ["backlog", "planned", "in_progress", "review", "ready_to_merge"]
    for i in ids:
        board.create(f"t {i}", status=i)
    cols = {c["id"]: c["title"] for c in api_board.board_columns(cfg)}
    for i in ids:
        assert cols[i] == w.LANES[i][0]
    assert cols["needs_human"] == "Needs you" and "testing" not in cols


def test_old_style_workflow_and_titles_still_load():
    wf = w.parse_workflow([{"id": "backlog", "title": "Plan", "roles": ["planner"]},
                           {"id": "qa", "title": "Quality", "roles": ["tester"]}])
    assert w.lane_label("backlog", wf) == "Ideas" and w.lane_label("qa", wf) == "Quality"
    assert w.lane_label("zzz", wf) == "zzz"
    assert w.default_workflow().get("planned").title == "Ready"
