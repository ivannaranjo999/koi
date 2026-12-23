"""Dashboard Workflow and role endpoints (T-092)."""

import json

from koi import paths, prompts, settings as settings_mod
from koi.board import Board
from test_supervisor_web import call, home, web  # noqa: F401  (fixtures)

W = "/api/projects/webby/workflow"
R = "/api/projects/webby/roles"


def post(web, path, body, **kw):
    status, text = call(web + path, body, **kw)
    return status, json.loads(text)


def get(web, path):
    status, text = call(web + path)
    return status, json.loads(text)


def stages(web):
    return get(web, W)[1]["stages"]


def test_get_workflow_default(web):
    status, d = get(web, W)
    assert status == 200 and d["source"] == "default" and d["errors"] == []
    assert [s["id"] for s in d["stages"]][:3] == ["backlog", "planned", "in_progress"]
    assert "programmer" in d["roles"] and "_common" not in d["roles"] and "solo" in d["presets"]
    assert get(web, "/api/projects/nope/workflow")[0] == 404


def test_save_valid_stages_and_preset(web):
    st = stages(web)
    st[2]["title"] = "Make"
    status, d = post(web, W, {"stages": st})
    assert status == 200 and d["changed"] and d["workflow"]["source"] == "custom"
    assert next(s for s in stages(web) if s["id"] == "in_progress")["title"] == "Make"
    status, d = post(web, W, {"preset": "solo"})
    assert status == 200, d
    assert d["workflow"]["preset"] == "solo"
    assert post(web, W, {"preset": "solo"})[1]["changed"] is False


def test_stage_tool_survives_dashboard_save(web):
    """A stage's `tool:` override must round-trip: saving another stage's title keeps it (T-094)."""
    st = stages(web)
    st[1]["tool"] = "claude"  # planned: pin the build's executor
    assert post(web, W, {"stages": st})[0] == 200
    assert next(s for s in stages(web) if s["id"] == "planned")["tool"] == "claude"
    st = stages(web)
    st[2]["title"] = "Build"  # edit a different stage, as the Workflow page does
    status, d = post(web, W, {"stages": st})
    assert status == 200, d
    assert next(s for s in stages(web) if s["id"] == "planned")["tool"] == "claude"
    assert "tool: claude" in settings_mod.file_for("project", "webby").read_text()


def test_invalid_rejected_and_nothing_written(web):
    st = stages(web)
    bad = [dict(s) for s in st]
    bad[2]["on_pass"] = "nowhere"
    status, d = post(web, W, {"stages": bad})
    assert status == 400 and d["errors"]
    status, d = post(web, W, {"stages": [dict(st[0], roles=["nosuchrole"])] + st[1:]})
    assert status == 400 and any("nosuchrole" in e for e in d["errors"])
    assert post(web, W, {"stages": "x"})[0] == 400 and post(web, W, {"preset": "bogus"})[0] == 400
    assert get(web, W)[1]["source"] == "default"


def test_removing_occupied_stage_needs_move_to(web):
    Board(paths.board_dir("webby")).create("t", "b", status="review")
    status, d = post(web, W, {"preset": "solo"})
    assert status == 400 and "review" in d["error"] and get(web, W)[1]["source"] == "default"
    status, d = post(web, W, {"preset": "solo", "move_to": "review"})  # removed itself
    assert status == 400
    status, d = post(web, W, {"preset": "solo", "move_to": "in_progress"})
    assert status == 200 and len(d["moved"]) == 1
    assert Board(paths.board_dir("webby")).get(d["moved"][0]).status == "in_progress"


def test_workflow_needs_token_and_put_works(web):
    assert call(web + W, {"preset": "solo"}, token="wrong")[0] == 403
    import urllib.request
    req = urllib.request.Request(web + W, data=b'{"preset":"solo"}', method="PUT",
                                 headers={"X-Koi-Token": "tok", "Content-Type": "application/json"})
    assert urllib.request.urlopen(req).status == 200
    req = urllib.request.Request(web + W, data=b'{"preset":"standard"}', method="PUT",
                                 headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req)
        assert False
    except urllib.error.HTTPError as e:
        assert e.code == 403


def test_roles_list_save_reset_diff(web):
    d = get(web, R)[1]
    assert {"name": "programmer", "kind": "built-in"} in d["roles"]
    status, d = get(web, R + "/programmer")
    assert status == 200 and d["text"] == prompts.builtin_text("programmer") and d["kind"] == "built-in"
    assert get(web, R + "/programmer/diff")[1]["same"] is True
    status, d = post(web, R + "/programmer", {"text": "# mine\nline\n"})
    assert status == 200 and d["role"]["kind"] == "override" and d["role"]["differs"]
    assert (paths.project_roles_dir("webby") / "programmer.md").read_text() == "# mine\nline\n"
    diff = get(web, R + "/programmer/diff")[1]
    assert not diff["same"] and "+# mine" in diff["diff"]
    status, d = post(web, R + "/programmer/reset", {})
    assert status == 200 and d["role"]["kind"] == "built-in"
    assert not (paths.project_roles_dir("webby") / "programmer.md").exists()


def test_custom_role_and_reset_deletes_it(web):
    assert post(web, R + "/poet", {"text": "write poems"})[0] == 200
    assert {"name": "poet", "kind": "custom"} in get(web, R)[1]["roles"]
    assert get(web, R + "/poet/diff")[1]["diff"].count("+write poems") == 1
    status, d = post(web, R + "/poet/reset", {})
    assert status == 200 and d["deleted"] and get(web, R + "/poet")[0] == 404
    assert post(web, R + "/ghost/reset", {})[0] == 404


def test_role_traversal_and_bad_input_rejected(web, home):
    for name in ("..", "%2e%2e%2fx", "..%2f..%2fevil", "_common", "a.b", "%2Fetc%2Fpasswd"):
        assert post(web, f"{R}/{name}", {"text": "x"})[0] == 400, name
        assert get(web, f"{R}/{name}")[0] in (400, 404), name
        assert post(web, f"{R}/{name}/reset", {})[0] == 400, name
    assert not list(home.rglob("evil*")) and not (home / "x.md").exists()
    assert post(web, R + "/programmer", {"text": "  "})[0] == 400
    assert post(web, R + "/programmer", {"text": 5})[0] == 400
    assert call(web + R + "/programmer", {"text": "x"}, token="bad")[0] == 403


def test_workflow_view_offers_presets_and_page_has_tab(web):
    d = get(web, W)[1]
    assert [s["id"] for s in d["preset_stages"]["solo"]] == ["backlog", "in_progress", "done"]
    html = call(web + "/")[1]
    assert 'data-tab="workflow"' in html and 'id="tab-workflow"' in html


def test_view_carries_legend_side_lanes_and_release_only_when_branches_differ(web):
    d = get(web, W)[1]
    assert d["legend"]["agent"] == "an AI works on it" and set(d["legend"]) == {"agent", "automatic", "human", "approve"}
    assert [s["id"] for s in d["side_lanes"]] == ["needs_human", "paused"]
    assert [s["label"] for s in d["side_lanes"]] == ["Needs you", "Paused"]
    settings_mod.set_value("project", "webby", "git.work_branch", "main")  # same as release_branch
    assert get(web, W)[1]["release"]["enabled"] is False
    settings_mod.set_value("project", "webby", "git.work_branch", "dev")
    rel = get(web, W)[1]["release"]
    assert rel["enabled"] is True and rel["work_branch"] == "dev" and rel["unreleased"] == []
    assert rel["next_check"].startswith("every ") and rel["next_check"].endswith("while koi runs")


def test_served_page_has_no_pick_up_and_saving_still_works_with_view_fields(web):
    html = call(web + "/")[1]
    assert "pick up" not in html.lower()
    st = stages(web)
    assert "label" in st[0] and "description" in st[0]  # view-only fields ride along in the editor
    assert post(web, W, {"stages": st})[0] == 200  # first save writes the workflow block
    status, d = post(web, W, {"stages": stages(web)})
    assert status == 200 and d["changed"] is False


def test_stage_skills_survive_dashboard_save(web):
    """A stage's `skills:` (also `[]` = none) must round-trip through a Workflow-tab save (T-242)."""
    st = stages(web)
    st[1]["skills"] = []
    assert post(web, W, {"stages": st})[0] == 200
    assert next(s for s in stages(web) if s["id"] == "planned")["skills"] == []
    st = stages(web)
    st[2]["title"] = "Build"
    assert post(web, W, {"stages": st})[0] == 200
    assert next(s for s in stages(web) if s["id"] == "planned")["skills"] == []
    assert "skills: []" in settings_mod.file_for("project", "webby").read_text()
