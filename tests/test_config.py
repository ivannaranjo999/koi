

def test_cheap_defaults_and_overrides():
    from koi import config as c
    assert c.DEFAULT_ROLES["programmer"].max_turns == 30 and c.DEFAULT_ROLES["uiux"].max_turns == 30
    assert c.DEFAULT_ROLES["reviewer"].max_turns == 15 and c.DEFAULT_ROLES["tester"].max_turns == 15
    assert c.DEFAULT_ROLES["planner"].max_turns == 40 and c.DEFAULT_ROLES["resolver"].max_turns == 30
    r = c._default_routing()
    assert r["programmer"]["large"] == r["uiux"]["large"] == "medium" and r["planner"]["large"] == "large"
    m = c._build_models({})
    assert m.escalate_after == 2
    assert c._build_models({"escalate_after": 1}).escalate_after == 1
    assert c._build_models({"routing": {"programmer": {"large": "large"}}}).routing["programmer"]["large"] == "large"
    import pytest
    with pytest.raises(ValueError):
        c._build_models({"escalate_after": 0})


def _load_yaml(tmp_path, extra=""):
    from koi import config as c
    p = tmp_path / "p.yaml"
    p.write_text(f"project:\n  name: wf\n  repo: {tmp_path}\n{extra}")
    return c.load(p, with_secrets=False)


def test_workflow_key_absent_gives_default(tmp_path):
    from koi.workflow import default_workflow
    assert _load_yaml(tmp_path).workflow.ids == default_workflow().ids


def test_workflow_preset_and_list(tmp_path):
    assert _load_yaml(tmp_path, "workflow: solo\n").workflow.ids == ["backlog", "in_progress", "done"]
    cfg = _load_yaml(tmp_path, "workflow:\n  - {id: a, roles: [planner]}\n  - {id: done, kind: automatic}\n")
    assert cfg.workflow.ids == ["a", "done"]


def test_invalid_workflow_lists_errors(tmp_path):
    import pytest
    with pytest.raises(ValueError, match="invalid workflow.*no end stage|invalid workflow.*end stage"):
        _load_yaml(tmp_path, "workflow:\n  - {id: a, roles: [planner], on_pass: a}\n")
    with pytest.raises(ValueError, match="unknown workflow preset"):
        _load_yaml(tmp_path, "workflow: nope\n")
