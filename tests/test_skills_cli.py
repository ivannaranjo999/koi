"""`koi skill` (T-243) and the doctor's per-role skill check. Nothing real runs: KOI_HOME is temporary."""
import json

import pytest
import yaml

from koi import cli, config as config_mod, doctor, paths, projects, skills
from koi.config import Config


def mk(base, name, desc="Does a thing", body="body\n"):
    d = base / name
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {desc}\n---\n{body}")
    (d / "data.txt").write_text("data")
    (d / "__pycache__").mkdir()
    (d / "__pycache__" / "x.pyc").write_text("x")
    return d


@pytest.fixture
def bundled(tmp_path, monkeypatch):
    b = tmp_path / "bundled"
    b.mkdir()
    monkeypatch.setattr(skills, "bundled_dir", lambda: b)
    return b


@pytest.fixture
def proj(repo, monkeypatch, bundled):
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    projects.init_project(repo, "demo")
    monkeypatch.chdir(repo)
    return "demo"


def run(*argv):
    try:
        return cli.main(["skills", *argv])
    except SystemExit as e:  # koi exits through SystemExit for refusals
        return e.code


def machine():
    d = yaml.safe_load(paths.global_config().read_text()) or {}
    return (d.get("defaults") or {}).get("skills", {}).get("roles", {})


def project():
    return (yaml.safe_load(paths.project_config("demo").read_text()) or {}).get("skills", {}).get("roles", {})


def listing(capsys, *extra):
    assert run("list", "--json", *extra) == 0
    return {r["name"]: r for r in json.loads(capsys.readouterr().out)}


def test_add_then_list_json_shows_source_roles_and_size(proj, tmp_path, capsys):
    src = mk(tmp_path, "my-skill", desc="Writes release notes")
    assert run("add", str(src)) == 0
    assert (paths.skills_dir() / "my-skill" / "SKILL.md").is_file()
    assert not (paths.skills_dir() / "my-skill" / "__pycache__").exists()  # caches are not copied
    capsys.readouterr()
    row = listing(capsys)["my-skill"]
    md = (src / "SKILL.md").stat().st_size
    assert row["source"] == "user" and row["description"] == "Writes release notes"
    assert row["roles"] == []
    assert row["approx_tokens"] == md // 4
    assert row["folder_bytes"] == (paths.skills_dir() / "my-skill" / "SKILL.md").stat().st_size + len("data")


def test_list_text_and_bundled_source(proj, bundled, capsys):
    mk(bundled, "builtin", desc="Shipped")
    assert run("list") == 0
    out = capsys.readouterr().out
    assert "builtin" in out and "bundled" in out and "Shipped" in out and "TOKENS" in out


def test_add_refuses_bad_folders_and_keeps_existing(proj, tmp_path, capsys):
    nodesc = tmp_path / "nodesc"
    nodesc.mkdir()
    (nodesc / "SKILL.md").write_text("---\nname: nodesc\n---\nno description\n")
    assert run("add", str(nodesc)) == 1
    assert "description" in capsys.readouterr().err
    assert run("add", str(tmp_path / "missing")) == 1
    assert run("add", str(mk(tmp_path, "bad_name"))) == 1  # underscore is not allowed in skill names
    good = mk(tmp_path, "keep", desc="first")
    assert run("add", str(good)) == 0
    other = mk(tmp_path / "other", "keep", desc="second")
    assert run("add", str(other)) == 1  # exists: needs --force
    assert "first" in (paths.skills_dir() / "keep" / "SKILL.md").read_text()
    assert run("add", str(other), "--force") == 0
    assert "second" in (paths.skills_dir() / "keep" / "SKILL.md").read_text()


def test_add_refuses_symlink_escape_and_own_folder(proj, tmp_path, capsys):
    src = mk(tmp_path, "linky")
    (src / "out").symlink_to(tmp_path)  # points outside the folder
    assert run("add", str(src)) == 1
    assert "symlink" in capsys.readouterr().err
    assert not (paths.skills_dir() / "linky").exists()
    assert run("add", str(paths.skills_dir())) == 1  # the skills folder itself


def test_assign_machine_wide_and_project_and_clear(proj, tmp_path, bundled, capsys):
    mk(bundled, "lint", desc="Lints")
    assert run("assign", "programmer", "lint") == 0
    assert machine() == {"programmer": ["lint"]}
    assert run("assign", "reviewer", "lint", "-p", "demo") == 0
    assert project() == {"reviewer": ["lint"]}
    capsys.readouterr()
    rows = listing(capsys, "-p", "demo")
    assert set(rows["lint"]["roles"]) == {"programmer", "reviewer"}
    assert run("assign", "reviewer", "--clear", "-p", "demo") == 0
    assert project() == {}
    assert "skills" not in yaml.safe_load(paths.project_config("demo").read_text())
    assert run("assign", "reviewer", "--clear", "-p", "demo") == 0  # already clear: no change
    assert "unchanged" in capsys.readouterr().out


def test_assign_refusals_write_nothing(proj, bundled, capsys):
    before = paths.project_config("demo").read_text()
    assert run("assign", "programmer", "no-such-skill", "-p", "demo") == 1
    assert "unknown skill" in capsys.readouterr().err
    assert run("assign", "../evil", "x") == 1
    assert run("assign", "programmer") == 1  # no names and no --clear
    assert run("assign", "programmer", "x", "--clear") == 1
    assert run("assign", "programmer", "x", "-p", "nope") == 1
    assert paths.project_config("demo").read_text() == before


def test_assign_keeps_comments_in_project_file(proj, bundled):
    mk(bundled, "lint")
    p = paths.project_config("demo")
    p.write_text(p.read_text() + "\n# keep me\n")
    assert run("assign", "programmer", "lint", "-p", "demo") == 0
    assert "# keep me" in p.read_text()
    assert project() == {"programmer": ["lint"]}


def test_remove_user_skill_and_refusals(proj, tmp_path, bundled, capsys):
    assert run("add", str(mk(tmp_path, "temp"))) == 0
    assert run("assign", "programmer", "temp") == 0
    assert run("remove", "temp") == 1  # still assigned: nothing removed
    assert "programmer" in capsys.readouterr().err
    assert (paths.skills_dir() / "temp").is_dir()
    assert run("assign", "programmer", "--clear") == 0
    assert run("remove", "temp") == 0
    assert not (paths.skills_dir() / "temp").exists()


def test_remove_bundled_and_unknown(proj, bundled, capsys):
    mk(bundled, "shipped")
    assert run("remove", "shipped") == 1
    assert "bundled" in capsys.readouterr().err
    assert run("remove", "ghost") == 1
    assert run("remove", "Bad_Name") == 1


def test_remove_user_override_restores_bundled(proj, tmp_path, bundled, capsys):
    mk(bundled, "same", desc="bundled one")
    assert run("add", str(mk(tmp_path / "mine", "same", desc="mine"))) == 0
    assert "overrides the bundled" in capsys.readouterr().out
    assert run("assign", "programmer", "same") == 0
    assert run("remove", "same") == 0  # the bundled copy is used again, so the assignment stays valid
    assert "used again" in capsys.readouterr().out


def test_no_action_is_usage_error(proj):
    with pytest.raises(SystemExit) as e:
        cli.main(["skills"])
    assert e.value.code != 0


def test_list_warns_about_invalid_user_folder(proj, capsys):
    bad = paths.skills_dir() / "broken"
    bad.mkdir(parents=True)
    assert run("list") == 0
    assert "skipped user skill" in capsys.readouterr().err


# ---------------------------------------------------------------- doctor


@pytest.fixture
def cfg(repo, tmp_path):
    d = tmp_path / "proj"
    d.mkdir()
    return Config(name="p", repo=repo, dir=d)


def test_doctor_none_assigned_is_informational(cfg, bundled):
    cfg.skills.roles = {}
    [c] = doctor.check_skills(cfg)
    assert c.ok and not c.required and "none assigned" in c.detail


def test_doctor_shows_each_role_and_flags_broken(cfg, bundled):
    mk(bundled, "good", desc="fine")
    bad = mk(bundled, "linked")
    (bad / "SKILL.md").write_text("---\nname: linked\ndescription: x\n---\nsee [run](scripts/run.sh)\n")
    cfg.skills.roles = {"programmer": ["good"], "reviewer": ["linked", "gone"]}
    checks = {c.name: c for c in doctor.check_skills(cfg)}
    assert checks["skills programmer"].ok
    assert "good [bundled]" in checks["skills programmer"].detail
    rev = checks["skills reviewer"]
    assert not rev.ok and not rev.required
    assert "scripts/run.sh not found" in rev.detail and "gone (not found)" in rev.detail
    assert "koi skill ls" in rev.fix


def test_doctor_link_inside_folder_loads(cfg, bundled):
    d = mk(bundled, "docs")
    (d / "guide.md").write_text("# guide\n")
    (d / "SKILL.md").write_text("---\nname: docs\ndescription: x\n---\nsee [guide](guide.md#top) and [web](https://x.example)\n")
    cfg.skills.roles = {"planner": ["docs"]}
    [c] = doctor.check_skills(cfg)
    assert c.ok, c.detail


def test_doctor_link_outside_folder_is_broken(cfg, bundled, tmp_path):
    d = mk(bundled, "escape")
    (d / "SKILL.md").write_text("---\nname: escape\ndescription: x\n---\n[up](../secret.txt)\n")
    cfg.skills.roles = {"planner": ["escape"]}
    [c] = doctor.check_skills(cfg)
    assert not c.ok and "outside the skill folder" in c.detail


