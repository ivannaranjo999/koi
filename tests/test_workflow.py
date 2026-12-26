import pytest

from koi import board, workflow as w


def _stages(*specs):
    return w.Workflow([w.Stage(**s) for s in specs])


def _ok():
    return [
        dict(id="a", roles=["planner"], on_pass="b"),
        dict(id="b", roles=["programmer"], on_pass="done"),
        dict(id="done", kind="automatic"),
    ]


def test_default_ids_match_board_statuses():
    stages = [s for s in board.STATUSES if s not in ("needs_human", "paused", "split", "dropped")]
    assert w.preset("standard").ids == stages
    assert w.default_workflow().ids == [s for s in stages if s != "testing"]


@pytest.mark.parametrize("name", w.PRESETS)
def test_presets_validate(name):
    assert w.validate(w.preset(name)) == []
    assert w.parse_workflow(name).ids == w.preset(name).ids


def test_preset_shapes():
    assert w.preset("solo").ids == ["backlog", "in_progress", "done"]
    assert w.preset("docs-only").ids == ["backlog", "in_progress", "review", "done"]
    s = w.preset("strict")
    assert s.ids[s.ids.index("review") + 1] == "security" and s.get("review").on_pass == "security"
    with pytest.raises(ValueError):
        w.preset("nope")


def test_only_planned_may_be_unreachable_with_a_builder_first():
    """Split parts land in `planned`; any other stage nothing leads to is a mistake."""
    flow = [dict(id="backlog", roles=["builder"], on_pass="done"), dict(id="planned", kind="automatic", on_pass="done"),
            dict(id="done", kind="automatic")]
    assert w.validate(_stages(*flow)) == []
    flow.insert(2, dict(id="testing", roles=["tester"], on_pass="done"))
    assert w.validate(_stages(*flow)) == ["stage 'testing' is not reachable from the first stage 'backlog'"]


def test_absent_is_default():
    assert w.parse_workflow(None).ids == w.default_workflow().ids


def test_parse_list_defaults():
    wf = w.parse_workflow([{"id": "a", "roles": ["planner"]}, {"id": "done", "kind": "automatic"}])
    assert wf.get("a").on_pass == "done" and wf.get("a").on_fail == "needs_human"
    assert w.validate(wf) == []
    with pytest.raises(ValueError):
        w.parse_workflow([{"id": "a", "bogus": 1}])
    with pytest.raises(ValueError):
        w.parse_workflow(5)


def test_valid_minimal():
    assert w.validate(_stages(*_ok())) == []


def test_empty():
    assert "no stages" in w.validate(w.Workflow([]))[0]


def test_duplicate_ids():
    specs = _ok() + [dict(id="a", roles=["x"])]
    assert any("duplicate stage id 'a'" in e for e in w.validate(_stages(*specs)))


def test_unknown_kind():
    specs = _ok()
    specs[0]["kind"] = "robot"
    assert any("unknown kind 'robot'" in e for e in w.validate(_stages(*specs)))


def test_unknown_target():
    specs = _ok()
    specs[0]["on_pass"] = "zzz"
    specs[1]["on_fail"] = "yyy"
    errs = w.validate(_stages(*specs))
    assert any("on_pass target 'zzz'" in e for e in errs) and any("on_fail target 'yyy'" in e for e in errs)


def test_unreachable():
    specs = _ok() + [dict(id="orphan", roles=["x"])]
    assert any("'orphan' is not reachable" in e for e in w.validate(_stages(*specs)))


def test_missing_end_stage():
    errs = w.validate(_stages(dict(id="a", roles=["planner"], on_pass="a")))
    assert any("end stage" in e for e in errs)


def test_unbounded_cycle():
    specs = _ok()
    specs[1]["on_fail"] = "a"
    specs[0]["max_loops"] = 0
    specs[1]["max_loops"] = 0
    assert any("max_loops" in e for e in w.validate(_stages(*specs)))
    specs[1]["max_loops"] = 2  # one bounded stage in the cycle is enough
    assert w.validate(_stages(*specs)) == []


def test_stage_tool_is_optional_and_parsed():
    wf = w.parse_workflow([{"id": "a", "roles": ["planner"]}, {"id": "b", "roles": ["programmer"], "tool": "claude"},
                         {"id": "done", "kind": "automatic"}])
    assert [s.tool for s in wf.stages] == [None, "claude", None]
    assert w.validate(wf) == []


def test_unknown_stage_tool_is_rejected_by_validate(fake_tool):
    wf = w.parse_workflow([{"id": "a", "roles": ["planner"], "tool": "nope"},
                         {"id": "done", "kind": "automatic"}])
    errs = w.validate(wf)
    assert any("unknown tool 'nope'" in e and "claude" in e for e in errs), errs
    wf.stages[0].tool = "fake"  # a registered executor is fine
    assert w.validate(wf) == []


def test_stage_tool_must_be_a_name():
    with pytest.raises(ValueError, match="tool must be a name"):
        w.parse_workflow([{"id": "a", "roles": ["planner"], "tool": ["claude"]}, {"id": "done", "kind": "automatic"}])


def test_depth_counts_from_planned_on():
    wf = w.preset("standard")
    assert [wf.depth(i) for i in ["backlog", "planned", "in_progress", "review", "testing", "ready_to_merge"]] \
        == [0, 0, 1, 2, 3, 4]
    assert wf.depth("needs_human") == 0  # not a workflow status
    assert wf.depth("unknown") == 0


def test_depth_without_planned_stage_counts_first_stage_as_zero():
    wf = w.preset("solo")
    assert [wf.depth(i) for i in ["backlog", "in_progress", w.END]] == [0, 1, 2]


def test_depth_with_custom_stage_order():
    wf = w.Workflow([
        w.Stage(id="backlog", title="B", kind="agent", roles=["planner"], on_pass="planned"),
        w.Stage(id="planned", title="P", kind="automatic", roles=[], on_pass="review"),
        w.Stage(id="review", title="R", kind="agent", roles=["reviewer"], on_pass=w.END),
        w.Stage(id=w.END, title="D", kind="automatic", roles=[], on_pass=w.END),
    ])
    assert wf.depth("review") == 1
    assert wf.depth("backlog") == 0
