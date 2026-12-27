"""A project with steps and role files of its own: names koi never had, set up and run as docs/workflow.md says."""

import io
import re
import sys
from pathlib import Path

import pytest
import yaml

from koi import cli, config as config_mod, paths, projects
from koi.workflow import parse_workflow, validate

from conftest import write_result
from engine_helpers import happy_agent, make_engine, run_until_quiet

DOC = (Path(__file__).resolve().parent.parent / "docs" / "workflow.md").read_text()
SECTION = DOC.split("\n## Your own stages and roles\n")[1].split("\n## ")[0]
STAGES = re.search(r"```yaml\n(.*?)```", SECTION, re.S).group(1)
ROLES = dict(re.findall(r"`(my-[a-z]+)\.md`:\n\n```markdown\n(.*?)```", SECTION, re.S))


@pytest.fixture
def own(repo, monkeypatch):
    """A project set up with the commands of the page."""
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    projects.init_project(repo, "demo", work_branch=None)
    for name, text in ROLES.items():
        _pipe(monkeypatch, "role", "set", name, "--from", "-", text=text)
    _pipe(monkeypatch, "workflow", "set", "--from", "-", text=STAGES)
    cfg = config_mod.load("demo", with_secrets=False)
    cfg.git.push = cfg.sweep.enabled = cfg.jobs.enabled = False
    return cfg


def _pipe(monkeypatch, *argv, text):
    monkeypatch.setattr(sys, "stdin", io.StringIO(text))
    assert cli.main(["-p", "demo", "--no-input", *argv]) == 0


def _team(seen, verdicts):
    """The agents of the list; my-tester answers `verdicts` in turn."""
    def script(role, spec):
        seen.append(spec)
        if role == "my-planner":
            write_result(spec, {"status": "success", "summary": "planned"}, "# plan\nAdd feature.py\n")
        elif role == "my-tester":
            write_result(spec, {"status": "success", "verdict": verdicts.pop(0), "summary": "tested"}, "# tested\n")
        else:
            happy_agent({"builder": "programmer"}.get(role, role), spec)
    return script


def test_the_documented_example_is_complete():
    assert set(ROLES) == {"my-planner", "my-tester"}
    wf = parse_workflow(yaml.safe_load(STAGES))
    assert validate(wf) == []
    assert [r for s in wf.stages for r in s.roles] == ["my-planner", "builder", "reviewer", "my-tester"]


@pytest.mark.parametrize("verdicts, runs", [
    (["pass"], ["my-planner", "builder", "reviewer", "my-tester"]),
    (["fail", "pass"], ["my-planner", "builder", "reviewer", "my-tester", "builder", "reviewer", "my-tester"])])
def test_idea_to_done(own, verdicts, runs):
    seen = []
    e = make_engine(own, _team(seen, verdicts))
    t = e.board.create("Add feature")
    run_until_quiet(e)
    t = e.board.get(t.id)
    assert [s.role for s in seen] == runs, t.body
    assert t.body.count("my-tester sent it back (fail), back to the builder") == len(runs) // 7
    if t.status == "ready_to_merge":
        assert e.merge(t)
    assert e.board.get(t.id).status == "done"
    assert (own.repo / "feature.py").exists()


def test_runs_of_own_roles_have_tools_a_model_and_their_prompt(own):
    """`claude` refuses to start with an empty --allowedTools."""
    seen = []
    e = make_engine(own, _team(seen, ["pass"]))
    e.board.create("Add feature")
    run_until_quiet(e)
    for spec in (s for s in seen if s.role.startswith("my-")):
        assert spec.tools == ["Read", "Glob", "Grep", "Write", "Bash"]
        assert spec.model and spec.max_turns > 0
        assert ROLES[spec.role] in (spec.workdir / "ctx" / "system.md").read_text()


def test_own_role_keeps_the_tools_the_project_gives_it(own):
    path = paths.project_config("demo")
    path.write_text(path.read_text() + "roles:\n  my-tester: {tools: [Read, Write], max_turns: 9}\n  my-planner: {max_turns: 5}\n")
    roles = config_mod.load("demo", with_secrets=False).roles
    assert roles["my-tester"].tools == ["Read", "Write"] and roles["my-tester"].max_turns == 9
    assert "Bash" in roles["my-planner"].tools
