"""One column-name system (workflow.LANES) of the board and `koi status` (T-110)."""
from koi import config, ops, workflow as w
from koi.board import Board
from koi.store import Store
from koi.web import api_board
from test_supervisor_web import home, web  # noqa: F401  (fixtures)

def test_labels_identical_in_board_and_status(web, home):
    cfg = config.load("webby")
    board = Board.for_config(cfg)
    ids = ["backlog", "planned", "in_progress", "review", "testing", "ready_to_merge"]
    for i in ids:
        board.create(f"t {i}", status=i)
    cols = {c["id"]: c["title"] for c in api_board.board_columns(cfg)}
    text = ops.status_text(cfg, Store(cfg.db_path), board, False, all_tickets=True)
    for i in ids:
        assert cols[i] == w.LANES[i][0]
        assert f"[{cols[i]}]" in text
    assert cols["needs_human"] == "Needs you"


def test_old_style_workflow_and_titles_still_load():
    wf = w.parse_workflow([{"id": "backlog", "title": "Plan", "roles": ["planner"]},
                           {"id": "qa", "title": "Quality", "roles": ["tester"]}])
    assert w.lane_label("backlog", wf) == "Ideas" and w.lane_label("qa", wf) == "Quality"
    assert w.lane_label("zzz", wf) == "zzz"
    assert w.default_workflow().get("planned").title == "Ready"
