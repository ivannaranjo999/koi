"""A project with steps and role files of its own: names koi never had, set up and run as docs/workflow.md says."""

import io
import re
import sys
from pathlib import Path

import pytest
import yaml

from koi import cli, config as config_mod, jobs, paths, projects
from koi.workflow import parse_workflow, validate

from conftest import write_result
from engine_helpers import happy_agent, make_engine, run_until_quiet

DOC = (Path(__file__).resolve().parent.parent / "docs" / "workflow.md").read_text()
SECTION = DOC.split("\n## Your own stages and roles\n")[1].split("\n## ")[0]
STAGES = re.search(r"```yaml\n(.*?)```", SECTION, re.S).group(1)
ROLES = dict(re.findall(r"`(my-[a-z]+)\.md`:\n\n```markdown\n(.*?)```", SECTION, re.S))


@pytest.fixture(params=["my-", ""], ids=["names of the page", "names koi once shipped"])
def named(request):
    """Gives the page's text the names of a case: the page's own, or `planner` and `tester`, which koi once shipped
    and which are now names like any other."""
    return lambda text: text.replace("my-planner", f"{request.param}planner").replace("my-tester", f"{request.param}tester")


@pytest.fixture
def tester(named):
    return named("my-tester")


@pytest.fixture
def planner(named):
    return named("my-planner")


@pytest.fixture
def own(repo, monkeypatch, named):
    """A project set up with the commands of the page."""
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    projects.init_project(repo, "demo", work_branch=None)
    for name, text in ROLES.items():
        _pipe(monkeypatch, "set", "role", named(name), "--from", "-", text=text)
    _pipe(monkeypatch, "set", "workflow", "--from", "-", text=named(STAGES))
    cfg = config_mod.load("demo", with_secrets=False)
    cfg.git.push = cfg.sweep.enabled = False
    cfg.jobs.disabled = list(jobs.REGISTRY)
    return cfg


def _pipe(monkeypatch, *argv, text):
    monkeypatch.setattr(sys, "stdin", io.StringIO(text))
    assert cli.main(["-p", "demo", "--no-input", *argv]) == 0


def _team(seen, verdicts, planner, tester):
    """The agents of the list; the tester answers `verdicts` in turn."""
    def script(role, spec):
        seen.append(spec)
        if role == planner:
            write_result(spec, {"status": "success", "summary": "planned"}, "# plan\nAdd feature.py\n")
        elif role == tester:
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
def test_idea_to_done(own, named, planner, tester, verdicts, runs):
    seen = []
    e = make_engine(own, _team(seen, list(verdicts), planner, tester))
    t = e.board.create("Add feature")
    run_until_quiet(e)
    t = e.board.get(t.id)
    assert [s.role for s in seen] == [named(r) for r in runs], t.body
    plan = seen[1].workdir / "ctx" / "handoffs" / f"01-{planner}.md"
    assert seen[1].role == "builder" and "Add feature.py" in plan.read_text()
    assert t.body.count(f"{tester} sent it back (fail), back to the builder") == len(runs) // 7
    if t.status == "ready_to_merge":
        assert e.merge(t)
    assert e.board.get(t.id).status == "done"
    assert (own.repo / "feature.py").exists()


def test_runs_of_own_roles_have_tools_a_model_and_their_prompt(own, planner, tester):
    """`claude` refuses to start with an empty --allowedTools."""
    seen = []
    e = make_engine(own, _team(seen, ["pass"], planner, tester))
    e.board.create("Add feature")
    run_until_quiet(e)
    for spec in (s for s in seen if s.role in (planner, tester)):
        assert spec.tools == ["Read", "Glob", "Grep", "Write", "Bash"]
        assert spec.model and spec.max_turns > 0
        assert ROLES["my-planner" if spec.role == planner else "my-tester"] in (spec.workdir / "ctx" / "system.md").read_text()


def test_own_role_keeps_the_tools_the_project_gives_it(own, planner, tester):
    path = paths.project_config("demo")
    path.write_text(path.read_text() + f"roles:\n  {tester}: {{tools: [Read, Write]}}\n  {planner}: {{model: haiku}}\n")
    roles = config_mod.load("demo", with_secrets=False).roles
    assert roles[tester].tools == ["Read", "Write"] and roles[planner].model == "haiku"
    assert "Bash" in roles[planner].tools
