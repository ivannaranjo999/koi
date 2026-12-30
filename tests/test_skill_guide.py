"""The built-in design guide in `koi get skills`, and the hint for skills no run opens (T-577)."""
import json

import pytest

from koi import cli, config as config_mod, doctor, projects, skill_users, skills, ui_work
from koi.store import Store


@pytest.fixture
def demo(repo, monkeypatch):
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    projects.init_project(repo, "demo")


def add(name, body="Use our brand."):
    d = skills.user_dir() / name
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: d\n---\n{body}\n")


def run(*argv):
    try:
        return cli.main(list(argv))
    except SystemExit as e:
        return e.code


def guide(capsys):
    """(its line of the table, the whole output, its --json row)"""
    capsys.readouterr()
    assert run("get", "skills") == 0
    out = capsys.readouterr().out
    [line] = [ln for ln in out.splitlines() if ln.startswith("frontend-design  ")]
    assert run("get", "skills", "-o", "json") == 0
    [row] = [r for r in json.loads(capsys.readouterr().out) if r["name"] == ui_work.GUIDE]
    return " ".join(line.split()), out, row


def test_built_in_row_then_off(demo, capsys):
    line, out, row = guide(capsys)
    assert line.startswith("frontend-design built in every UI ticket - - ") and ui_work.BUILT_IN in out
    assert row["built_in"] and row["design_guide"] == {"demo": True} and row["roles"] == []
    assert run("-p", "demo", "set", "config", "skills.design_guide", "false") == 0
    line, _, row = guide(capsys)
    assert line.startswith("frontend-design built in off - - ") and row["design_guide"] == {"demo": False}


def test_own_skill_replaces_it(demo, capsys):
    add(ui_work.GUIDE)
    line, out, row = guide(capsys)
    assert line.startswith("frontend-design yours every UI ticket - - ") and not row["built_in"]
    assert "your skill replaces koi's built-in design guide" in out and ui_work.BUILT_IN not in out
    assert run("set", "role", "uiux", f"skills={ui_work.GUIDE}") == 0
    assert "yours uiux, every UI ticket" in guide(capsys)[0]
    assert run("set", "role", "uiux", "skills=") == 0
    assert run("delete", "skill", ui_work.GUIDE) == 0
    assert "built-in one takes its place" in capsys.readouterr().out and guide(capsys)[2]["built_in"]


def test_own_skill_without_text_does_not_replace_it(demo, capsys):
    add(ui_work.GUIDE, body="")
    assert ui_work.design_guide().startswith("# Frontend Design")
    assert "your SKILL.md has no text" in guide(capsys)[1]


@pytest.mark.parametrize("argv", [("delete", "skill", "frontend-design"), ("set", "role", "uiux", "skills=frontend-design")])
def test_the_built_in_one_cannot_be_removed_or_assigned(demo, capsys, argv):
    capsys.readouterr()
    assert run(*argv) == 1
    assert capsys.readouterr().err == f"koi: {ui_work.BUILT_IN}\n"


def logged(cfg, name, known, opened=0, unknown=0):
    store = Store(cfg.db_path)
    for i in range(known + unknown):
        store.add_skill_runs(i, [name])
        if i < known:
            store.set_skills_opened(i, [name] if i < opened else [])
    store.db.close()


@pytest.mark.parametrize("known, opened, unknown, role, hint", [
    (10, 0, 0, "uiux", True), (9, 0, 5, "uiux", False), (10, 1, 0, "uiux", False),
    (10, 0, 0, "programmer", False),  # no run gets it any more
])
def test_doctor_names_a_skill_no_run_opens(demo, known, opened, unknown, role, hint):
    add("pond")
    cfg = config_mod.load("demo")
    cfg.skills.roles = {role: ["pond"]}
    logged(cfg, "pond", known, opened, unknown)
    found = [c for c in doctor.check_skill_use(cfg) if c.name == "skill use pond"]
    assert bool(found) is hint
    assert not [c for c in doctor.check_skills(cfg) if c.name == "skill use pond"]  # the health scan runs this one
    if hint:
        assert not found[0].ok and not found[0].required and "none of the 10 runs" in found[0].detail


def test_koi_doctor_prints_the_hint(demo, monkeypatch):
    add("pond")
    cfg = config_mod.load("demo")
    cfg.skills.roles = {"uiux": ["pond"]}
    logged(cfg, "pond", 10)
    monkeypatch.setattr(doctor, "run_checks", lambda c: [])
    assert "skill use pond" in doctor.doctor(cfg)[0]


def test_nobody_has_to_open_the_guide(demo):
    add(ui_work.GUIDE)
    cfg = config_mod.load("demo")
    cfg.skills.roles = {"uiux": [ui_work.GUIDE]}
    logged(cfg, ui_work.GUIDE, 12)
    assert skill_users.never_opened(cfg) == {}
    cfg.skills.design_guide = False
    assert skill_users.never_opened(cfg) == {ui_work.GUIDE: 12}


def test_kai_suggests_skills_only_when_they_fit(tmp_path):
    from koi.kai import home, setup
    text = home.BRIEF.read_text()
    title = "Which skills would help here?"
    part = text.split(f'- "{title}"')[1].split('- "Add this skill"')[0]
    for said in ("at most three", "None needed", "never from memory alone", "ask first", "only after a clear yes",
                 "`koi create skill PATH`"):
        assert said in " ".join(part.split()), said
    for prompt in (setup.opening_prompt("demo", tmp_path), setup.idea_prompt("demo", tmp_path, "a shop", "T-1")):
        assert title in prompt and "only if one clearly fits" in prompt
