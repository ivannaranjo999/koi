"""`tool: human` on a workflow stage is shorthand for `kind: human` (T-096): no run, the ticket waits in the column."""

import pytest

from koi import executors
from koi.commands import workflow_cmd
from koi.executors import human
from koi.workflow import Stage, Workflow, parse_workflow, validate

from conftest import write_result
from test_engine import make_engine, run_until_quiet


def test_tool_human_is_kind_human_without_a_tool():
    wf = parse_workflow([{"id": "a", "roles": ["planner"]},
                         {"id": "signoff", "tool": "human"},
                         {"id": "done", "kind": "automatic"}])
    s = wf.get("signoff")
    assert (s.kind, s.tool, s.roles) == ("human", None, [])
    assert validate(wf) == []


def test_tool_human_with_kind_human_is_fine():
    wf = parse_workflow([{"id": "signoff", "kind": "human", "tool": "human"}, {"id": "done", "kind": "automatic"}])
    assert (wf.get("signoff").kind, wf.get("signoff").tool) == ("human", None)
    assert validate(wf) == []


@pytest.mark.parametrize("extra", [{"kind": "agent"}, {"kind": "automatic"}])
def test_tool_human_rejects_another_kind(extra):
    with pytest.raises(ValueError, match="tool human means kind human"):
        parse_workflow([{"id": "signoff", "tool": "human", **extra}, {"id": "done", "kind": "automatic"}])


def test_tool_human_rejects_a_command():
    with pytest.raises(ValueError, match="tool human cannot have a command"):
        parse_workflow([{"id": "signoff", "tool": "human", "command": "true"}, {"id": "done", "kind": "automatic"}])


def test_human_is_not_an_executor():
    # not a run tool: never a project `tool:`, never looked up by the engine
    assert human.NAME not in executors.names()
    assert human.NAME not in executors.project_names()
    with pytest.raises(executors.UnknownExecutorError):
        executors.get(human.NAME)


def test_a_stage_built_with_tool_human_is_rejected_by_validate():
    wf = Workflow([Stage(id="signoff", tool="human", on_pass="done"), Stage(id="done", kind="automatic", on_pass="done")])
    errs = validate(wf)
    assert any("tool 'human' is kind 'human'" in e for e in errs), errs


def test_table_shows_tool_human_as_human():
    wf = parse_workflow([{"id": "signoff", "tool": "human"}, {"id": "done", "kind": "automatic"}])
    lines = workflow_cmd._workflow_table(wf).splitlines()
    header = lines[0].split()
    cells = lines[1].split()
    assert cells[header.index("KIND")] == "human"


def test_tool_human_stage_never_creates_a_run_and_waits(cfg):
    cfg.workflow = parse_workflow([
        {"id": "draft", "roles": ["writer"]},
        {"id": "signoff", "tool": "human"},
        {"id": "done", "kind": "automatic"},
    ])
    cfg.roles_dir.mkdir(parents=True, exist_ok=True)
    (cfg.roles_dir / "writer.md").write_text("# writer\nDo the writer job.\n")
    e = make_engine(cfg, lambda role, spec: write_result(spec, {"status": "success"}))
    t = e.board.create("Write docs", status="draft")
    run_until_quiet(e, 6)
    assert e.board.get(t.id).status == "signoff"
    assert [r for r, _ in e.runner.started] == ["writer"]  # only the agent stage ran
    run_until_quiet(e, 6)
    assert e.board.get(t.id).status == "signoff"  # waits for a person
    assert len(e.runner.started) == 1

    e.board.update(t.id, status="done")  # a person moves it on, as for any human stage
    run_until_quiet(e, 3)
    assert e.board.get(t.id).status == "done"
    assert len(e.runner.started) == 1
