"""Solo lane: a small, normal-risk ticket skips the reviewer when `lane.solo` is on."""

import pytest

from conftest import git
from test_engine import happy_agent, make_engine, run_until_quiet, write_result


def _agent(complexity, risk):
    def agent(role, spec):
        if role == "planner":
            write_result(spec, {"status": "success", "next_role": "programmer", "summary": "plan",
                                "complexity": complexity, "risk": risk}, "# plan\n")
        else:
            happy_agent(role, spec)
    return agent


def _roles(cfg, complexity, risk, **lane):
    for k, v in lane.items():
        setattr(cfg.lane, k, v)
    e = make_engine(cfg, _agent(complexity, risk))
    t = e.board.create("Add feature")
    run_until_quiet(e)
    return e, e.board.get(t.id), [r for r, _ in e.runner.started]


def test_on_by_default(cfg):
    from koi.config import LaneConfig
    assert LaneConfig().solo is True and cfg.lane.solo_review == "sensitive_or_medium"
    _, t, roles = _roles(cfg, "small", "normal")
    assert roles == ["planner", "programmer", "reviewer", "tester"]  # the cfg fixture turns it off


def test_small_normal_skips_reviewer(cfg):
    e, t, roles = _roles(cfg, "small", "normal", solo=True)
    assert roles == ["planner", "programmer", "tester"] and t.status == "ready_to_merge"
    assert any(d["kind"] == "lane" and d["choice"] == "solo" for d in e.store.decisions(t.id))


@pytest.mark.parametrize("complexity,risk", [("medium", "normal"), ("small", "sensitive")])
def test_medium_or_sensitive_keeps_reviewer(cfg, complexity, risk):
    _, t, roles = _roles(cfg, complexity, risk, solo=True)
    assert roles == ["planner", "programmer", "reviewer", "tester"]


def test_solo_review_always_keeps_reviewer(cfg):
    _, t, roles = _roles(cfg, "small", "normal", solo=True, solo_review="always")
    assert "reviewer" in roles


def test_prompt_note_only_when_solo():
    from koi import prompts
    args = ("programmer", "T-1", "/work", [], True, "b", False)
    assert "Solo lane" in prompts.user_prompt(*args, solo=True)
    assert "Solo lane" not in prompts.user_prompt(*args)


def test_missing_lane_section_loads_defaults():
    from koi.config import _build, LaneConfig
    assert _build(LaneConfig, None) == LaneConfig()


def test_hotfix_never_solo(cfg):
    cfg.lane.solo = True
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Fix", complexity="small", risk="normal")
    assert e._solo(e.board.get(t.id)) is True
    t = e.board.create("Hot", complexity="small", risk="normal", hotfix=True)
    assert e._solo(e.board.get(t.id)) is False


def test_defaults_notice_once(cfg):
    from koi import paths
    paths.project_config(cfg.name).parent.mkdir(parents=True, exist_ok=True)
    paths.project_config(cfg.name).write_text("project:\n  name: test\n")
    e = make_engine(cfg, happy_agent)
    t = e.board.create("A")
    before = e.board.get(t.id).status
    e._defaults_notice()
    e._defaults_notice()
    assert sum("solo lane" in r["message"] for r in e.store.events(50)) == 1
    assert e.board.get(t.id).status == before
