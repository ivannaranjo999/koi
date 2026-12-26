"""`default` is the workflow koi ships and the one of a project without `workflow:`; `standard` stays a preset."""

import pytest

from koi import config, paths
from koi.workflow import default_workflow, parse_workflow, preset

from engine_helpers import happy_agent, make_engine


def _project(cfg, extra=""):
    path = paths.project_config(cfg.name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"project:\n  name: {cfg.name}\n  repo: {cfg.repo}\n{extra}")


def _stages(wf):
    return [(s.id, s.roles, s.on_pass) for s in wf.stages]


def test_stages_of_default():
    """The stages of the preset once called `lean`, without `testing`, which no ticket reached."""
    wf = default_workflow()
    assert [(s.id, s.title, s.kind, s.roles, s.model, s.on_pass, s.on_fail) for s in wf.stages] == [
        ("backlog", "Ideas", "agent", ["builder"], "auto", "review", "needs_human"),
        ("planned", "Ready", "automatic", [], "auto", "in_progress", "needs_human"),
        ("in_progress", "Building", "agent", ["builder"], "auto", "review", "needs_human"),
        ("review", "Review", "agent", ["reviewer", "diffreview"], "small", "ready_to_merge", "in_progress"),
        ("ready_to_merge", "Merging", "human", [], "auto", "done", "in_progress"),
        ("done", "Done", "automatic", [], "auto", "done", "needs_human"),
    ]


@pytest.mark.parametrize("extra", ["", "workflow: default\n"])
def test_missing_workflow_key_loads_default(cfg, extra):
    _project(cfg, extra)
    wf = config.load(cfg.name).workflow
    assert wf == default_workflow() and wf.name == "default"


def test_standard_keeps_the_old_stages(cfg):
    _project(cfg, "workflow: standard\n")
    wf = config.load(cfg.name).workflow
    assert wf.name == "standard"
    assert _stages(wf) == [
        ("backlog", ["planner"], "planned"), ("planned", [], "in_progress"), ("in_progress", ["programmer"], "review"),
        ("review", ["reviewer"], "testing"), ("testing", ["tester"], "ready_to_merge"), ("ready_to_merge", [], "done"),
        ("done", [], "done")]


def test_config_dataclass_uses_default(cfg):
    assert config.Config(name="x", repo=cfg.repo, dir=cfg.dir).workflow == default_workflow()
    assert parse_workflow(None) == preset("default")


def test_lean_is_not_a_name_any_more():
    with pytest.raises(ValueError, match="unknown workflow preset 'lean' .use default, design,"):
        parse_workflow("lean")


def test_stage_fallback_finds_a_stage_for_every_built_in_role(cfg):
    cfg.workflow = preset("default")
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Job")
    e.board.update(t.id, status="needs_human")
    for role, stage, on_pass in (("builder", "backlog", "review"), ("reviewer", "review", "ready_to_merge"),
                                 ("planner", "backlog", "planned"), ("programmer", "in_progress", "review"),
                                 ("tester", "testing", "ready_to_merge")):
        found = e._stage(e.board.get(t.id), role)
        assert (found.id, found.on_pass) == (stage, on_pass)
