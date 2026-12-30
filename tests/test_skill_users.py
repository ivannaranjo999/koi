"""Who gets a skill, and how many runs got and opened it (T-534)."""
import json
from pathlib import Path

import pytest

from engine_helpers import happy_agent, make_engine
from koi import cli, config as config_mod, feed_words, projects, skill_runs, skill_users, skills
from koi.board import Ticket
from koi.engine_parts.common import run_stage
from koi.store import Store
from koi.workflow import default_workflow
from workflows import own_planner


def add(name):
    d = skills.user_dir() / name
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: d\n---\nx\n")


def test_role_lists_and_stage_overrides(cfg):
    for n in ("a", "b"):
        add(n)
    cfg.workflow = default_workflow()
    cfg.skills.roles = {"uiux": ["a"], "programmer": ["a"], "reviewer": ["b"], "architect": ["b"]}
    got = skill_users.of_project(cfg)
    assert got["a"].gets == ["uiux"] and got["a"].idle == ["programmer"]
    assert got["b"].gets == ["architect", "reviewer"]
    cfg.workflow.get("review").skills = []  # the stage takes it away
    cfg.workflow.get("in_progress").skills = ["b"]
    got = skill_users.of_project(cfg)
    assert got["b"].idle == ["reviewer"]
    assert got["b"].gets == ["architect", "builder (in_progress)", "uiux (in_progress)"]
    assert got["a"].gets == ["uiux (backlog, planned)"]
    cfg.skills.roles["builder"] = ["a"]
    cfg.workflow = default_workflow()
    assert skill_users.of_project(cfg)["a"].gets == ["builder", "uiux"]


def test_run_stage_keeps_the_default_stage_for_a_role_out_of_place():
    """The rule `koi get skills` and the engine share: a role the ticket's stage does not run gets the default's stage."""
    wf = default_workflow()
    ticket = lambda status: Ticket(Path(), {"status": status, "role": "programmer"}, "")  # noqa: E731
    assert run_stage(ticket("backlog"), wf, "reviewer").id == "review"
    assert run_stage(ticket("review"), wf, "uiux").writes_code
    assert run_stage(ticket("in_progress"), wf, "uiux").id == "in_progress"
    assert run_stage(ticket("nowhere"), wf).id == "nowhere"


def test_words():
    w = skill_users.words
    assert w({}) == w({"x": []}) == "-"
    assert w({"x": ["uiux"], "y": ["uiux"]}) == "uiux"
    assert w({"x": ["uiux"], "y": [], "z": ["builder", "uiux"]}) == "x: uiux; z: builder, uiux"


@pytest.mark.parametrize("tool,args,found", [
    ("Read", {"file_path": "/work/ctx/skills/pond/SKILL.md"}, {"pond"}),
    ("Read", {"file_path": "/work/ctx/skills/pond/data/x.csv"}, {"pond"}),
    ("Read", {"file_path": "/work/ctx/skills/pond-2/SKILL.md"}, {"pond-2"}),
    ("Bash", {"command": "cat ../ctx/skills/*/SKILL.md"}, {"pond", "pond-2"}),
    ("Bash", {"command": "cd /work/ctx/skills/pond && cat SKILL.md"}, {"pond"}),
    ("Bash", {"command": "ls /work/ctx/skills/ /work/ctx/skills/pond"}, set()),
    ("Read", {"file_path": "/work/repo/skills/pond/SKILL.md"}, set()),
])
def test_opened(tool, args, found):
    action = feed_words.start(tool, args)
    assert skill_runs.opened([action], ["pond", "pond-2"]) == found


def test_failed_read_and_output_do_not_count():
    a = feed_words.start("Read", {"file_path": "/work/ctx/skills/pond/SKILL.md"})
    feed_words.finish(a, "no such file", True)
    b = feed_words.start("Bash", {"command": "false"})
    feed_words.finish(b, "/work/ctx/skills/pond/SKILL.md", True)
    assert skill_runs.opened([a, b], ["pond"]) == set()


def _stream(spec, path):
    (spec.workdir / "out" / "stream.jsonl").write_text(json.dumps({"type": "assistant", "message": {"id": "m", "content": [
        {"type": "tool_use", "id": "1", "name": "Read", "input": {"file_path": path}}]}}) + "\n"
        + json.dumps({"type": "result", "subtype": "success", "is_error": False, "num_turns": 2, "result": "ok"}) + "\n")


def test_engine_counts_runs(cfg):
    for n in ("pond", "other"):
        add(n)
    own_planner(cfg)
    cfg.skills.roles = {"planner": ["pond", "other"], "builder": ["pond"]}

    def agent(role, spec, *a):
        happy_agent(role, spec)
        if role == "planner":
            _stream(spec, "/work/ctx/skills/pond/SKILL.md")

    e = make_engine(cfg, agent)
    e.board.create("Idea", "")
    e.tick()
    assert e.store.skill_counts("2000") == {"pond": (1, 0, 1), "other": (1, 0, 1)}  # still running: not known
    e.tick()
    counts = skill_users.recent([cfg])
    assert counts["other"] == (1, 0, 0)
    assert counts["pond"] == (2, 1, 1)  # the builder got it too and still runs
    assert not e.store.events_of_kind("skills_error")


def test_old_runs_are_not_recent_and_no_database_is_made(cfg):
    assert skill_users.recent([cfg]) == {} and not cfg.db_path.exists()
    store = Store(cfg.db_path)
    store.add_skill_runs(1, ["pond"])
    store.db.execute("UPDATE skill_run SET ts='2001-01-01T00:00:00+00:00'")
    store.db.commit()
    assert skill_users.recent([cfg]) == {}


def test_ls_names_projects_idle_roles_and_counts(repo, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    projects.init_project(repo, "demo")
    add("pond")
    assert cli.main(["set", "role", "uiux", "skills=pond"]) == 0
    assert cli.main(["set", "role", "programmer", "skills=pond", "-p", "demo"]) == 0
    store = Store(config_mod.load("demo").db_path)
    for run in (1, 2, 3):
        store.add_skill_runs(run, ["pond"])
    store.set_skills_opened(1, ["pond"])
    store.set_skills_opened(2, [])
    capsys.readouterr()
    assert cli.main(["get", "skills"]) == 0
    out = capsys.readouterr().out
    assert out.splitlines()[0].split() == ["NAME", "FROM", "USED", "BY", "RUNS", "OPENED", "TOKENS", "SIZE", "DESCRIPTION"]
    assert out.splitlines()[2].split()[:5] == ["pond", "yours", "uiux", "3", "1"]
    assert "pond: assigned to programmer, but no run in demo" in out
    assert cli.main(["get", "skills", "-o", "json", "-p", "demo"]) == 0
    guide, row = json.loads(capsys.readouterr().out)
    assert guide["built_in"] and not row["built_in"] and row["design_guide"] == {}
    assert (row["runs"], row["opened"], row["unknown"], row["roles"]) == (3, 1, 1, ["uiux"])
    assert row["projects"] == {"demo": ["uiux"]}
