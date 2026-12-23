"""T-414: `lean` is the workflow of a project without `workflow:`; `standard` stays a preset."""

from koi import config, paths
from koi.workflow import default_workflow, parse_workflow, preset

from engine_helpers import happy_agent, make_engine, run_until_quiet


def _project(cfg, extra=""):
    path = paths.project_config(cfg.name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"project:\n  name: {cfg.name}\n  repo: {cfg.repo}\n{extra}")


def _stages(wf):
    return [(s.id, s.roles, s.on_pass) for s in wf.stages]


def test_missing_workflow_key_loads_lean(cfg):
    _project(cfg)
    wf = config.load(cfg.name).workflow
    assert wf.name == "lean" and _stages(wf) == _stages(preset("lean"))


def test_standard_keeps_the_old_stages(cfg):
    _project(cfg, "workflow: standard\n")
    wf = config.load(cfg.name).workflow
    assert wf.name == "standard" and _stages(wf) == _stages(default_workflow())


def test_config_dataclass_default_is_lean(cfg):
    assert config.Config(name="x", repo=cfg.repo, dir=cfg.dir).workflow.name == "lean"
    assert parse_workflow(None).name == "lean"


def test_ticket_in_testing_finishes_under_lean(cfg):
    cfg.workflow = preset("standard")
    cfg.git.auto_merge = True
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Job")
    e.board.update(t.id, status="planned", role="programmer")
    for _ in range(20):
        e.tick()
        if e.board.get(t.id).status == "testing":
            break
    cfg.workflow = preset("lean")
    run_until_quiet(e)
    assert e.board.get(t.id).status == "done"
    assert "tester" in [r["role"] for r in e.store.db.execute("SELECT role FROM runs").fetchall()]


def test_stage_fallback_finds_standard_stages_under_lean(cfg):
    cfg.workflow = preset("lean")
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Job")
    e.board.update(t.id, status="needs_human")
    for role, stage in (("planner", "backlog"), ("programmer", "in_progress"), ("reviewer", "review"),
                        ("tester", "testing")):
        assert e._stage(e.board.get(t.id), role).id == stage


def _notices(e):
    return [r["message"] for r in e.store.events(50) if "default workflow is now lean" in r["message"]]


def test_lean_notice_once(cfg):
    _project(cfg)
    e = make_engine(cfg, happy_agent)
    e._defaults_notice()
    e._defaults_notice()
    assert len(_notices(e)) == 1


def test_no_lean_notice_when_workflow_is_set(cfg):
    _project(cfg, "workflow: standard\n")
    e = make_engine(cfg, happy_agent)
    e._defaults_notice()
    assert not _notices(e)
