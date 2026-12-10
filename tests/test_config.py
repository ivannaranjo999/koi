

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
