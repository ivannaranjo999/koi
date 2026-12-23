"""One column-name system (workflow.LANES) and the config-derived workflow view (T-110)."""
import json

from koi import ops, settings as settings_mod, workflow as w
from koi.board import Board
from koi.config import Config
from koi.store import Store
from koi.web import server
from test_supervisor_web import call, home, web  # noqa: F401  (fixtures)

W = "/api/projects/webby/workflow"


def get(web, path):
    status, text = call(web + path)
    return status, json.loads(text)


def stage(d, sid):
    return next(s for s in d["stages"] if s["id"] == sid)


def test_labels_identical_in_board_workflow_api_and_status(web, home):
    cfg = server.load_project("webby")
    board = Board.for_config(cfg)
    ids = ["backlog", "planned", "in_progress", "review", "testing", "ready_to_merge"]
    for i in ids:
        board.create(f"t {i}", status=i)
    cols = {c["id"]: c["title"] for c in server.board_columns(cfg)}
    d = get(web, W)[1]
    text = ops.status_text(cfg, Store(cfg.db_path), board, False, all_tickets=True)
    for i in ids:
        assert cols[i] == stage(d, i)["label"] == w.LANES[i][0]
        assert f"[{cols[i]}]" in text
    assert [s["id"] for s in d["side_lanes"]] == ["needs_human", "paused"]
    assert cols["needs_human"] == "Needs you" and set(d["legend"]) == {"agent", "automatic", "human", "approve"}


def test_merging_follows_auto_merge(web, home):
    cfg = server.load_project("webby")
    work = cfg.git.work_branch
    if not cfg.git.auto_merge:
        settings_mod.set_value("project", "webby", "git.auto_merge", True)
    d = get(web, W)[1]
    st = stage(d, "ready_to_merge")
    assert st["kind"] == "automatic" and f"Merging into {work}" in st["description"]
    assert "roles" not in st and "model" not in st and "on_pass" in st
    settings_mod.set_value("project", "webby", "git.auto_merge", False)
    st = stage(get(web, W)[1], "ready_to_merge")
    assert st["kind"] == "human" and "waiting for you to merge the PR" in st["description"]
    done = stage(get(web, W)[1], "done")
    assert not {"on_pass", "on_fail", "max_loops"} & set(done)


def test_saving_does_not_persist_derived_kind(web, home):
    settings_mod.set_value("project", "webby", "git.auto_merge", True)
    d = get(web, W)[1]
    assert stage(d, "ready_to_merge")["kind"] == "automatic"
    status, text = call(web + W, {"stages": [dict(s) for s in d["stages"]]})
    assert status == 200, text
    _, raw = settings_mod.read_path("project", "webby", ["workflow"])
    assert next(s for s in raw if s["id"] == "ready_to_merge")["kind"] == "human"


def test_saving_without_stored_kind_keeps_stored_kind(web, home):
    settings_mod.set_value("project", "webby", "git.auto_merge", True)
    d = get(web, W)[1]
    stages = [{k: v for k, v in s.items() if k not in ("stored_kind", "label", "description")} for s in d["stages"]]
    status, text = call(web + W, {"stages": stages})
    assert status == 200, text
    _, raw = settings_mod.read_path("project", "webby", ["workflow"])
    assert next(s for s in raw if s["id"] == "ready_to_merge")["kind"] == "human"


def test_release_block(web, home):
    settings_mod.set_value("project", "webby", "git.work_branch", "main")
    settings_mod.set_value("project", "webby", "git.release_branch", "main")
    r = get(web, W)[1]["release"]
    assert r["enabled"] is False and r["unreleased"] == [] and r["next_check"]
    settings_mod.set_value("project", "webby", "git.work_branch", "dev")
    r = get(web, W)[1]["release"]
    assert r["enabled"] is True and r["work_branch"] == "dev" and r["release_branch"] == "main"


def test_old_style_workflow_and_titles_still_load():
    wf = w.parse_workflow([{"id": "backlog", "title": "Plan", "roles": ["planner"]},
                           {"id": "qa", "title": "Quality", "roles": ["tester"]}])
    assert w.lane_label("backlog", wf) == "Ideas" and w.lane_label("qa", wf) == "Quality"
    assert w.lane_label("zzz", wf) == "zzz"
    assert w.default_workflow().get("planned").title == "Ready"
