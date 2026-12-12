"""Skills core (T-242): discovery, validation, install, config/settings/workflow, engine ctx and prompt."""

import os
from pathlib import Path

import pytest
import yaml

from koi import config as config_mod, paths, settings, skills
from koi import workflow as w
from koi.prompts import user_prompt

from test_engine import happy_agent, make_engine, run_until_quiet


def mk(base: Path, name: str, desc="Does a thing", extra=True):
    d = base / name
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {desc}\n---\nbody\n")
    if extra:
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


def test_package_data_lists_bundled_dir():
    real = skills.bundled_dir()
    assert real.is_dir() and real.name == "skills" and real.parent.name == "koi"
    assert "skills/**/*" in (Path(__file__).parents[1] / "pyproject.toml").read_text()


def test_discover_user_overrides_bundled(bundled):
    mk(bundled, "alpha", "bundled alpha")
    mk(bundled, "beta")
    mk(skills.user_dir(), "alpha", "user alpha")
    found = skills.discover()
    assert set(found) == {"alpha", "beta"}
    assert found["alpha"].source == "user" and found["alpha"].description == "user alpha"
    assert found["beta"].source == "bundled"


def test_discover_skips_invalid(bundled):
    mk(bundled, "Bad_Name")
    (bundled / "nomd").mkdir()
    assert skills.discover() == {}


def test_validate(bundled, tmp_path):
    mk(bundled, "ok")
    assert skills.validate("ok") == []
    assert skills.validate("Nope!")
    assert "unknown skill" in skills.validate("missing")[0]
    (bundled / "empty").mkdir()
    assert "no SKILL.md" in skills.validate("empty")[0]
    outside = tmp_path / "secret.txt"
    outside.write_text("s")
    (bundled / "ok" / "link").symlink_to(outside)
    assert "outside" in skills.validate("ok")[0]
    assert "ok" not in skills.discover()


def test_install_skips_cache(bundled, tmp_path):
    mk(bundled, "alpha")
    (bundled / "alpha" / ".git").mkdir()
    done = skills.install(["alpha", "ghost"], tmp_path / "dest")
    assert [s.name for s in done] == ["alpha"]
    assert (tmp_path / "dest" / "alpha" / "SKILL.md").is_file() and (tmp_path / "dest" / "alpha" / "data.txt").is_file()
    assert not (tmp_path / "dest" / "alpha" / "__pycache__").exists()
    assert not (tmp_path / "dest" / "alpha" / ".git").exists()


def test_for_stage_precedence(bundled):
    for n in ("a", "b", "c"):
        mk(bundled, n)
    cfg = config_mod.Config(name="t", repo=Path("."), dir=Path("."))
    cfg.skills.roles = {"programmer": ["a", "b"]}
    assert skills.for_stage(cfg, w.Stage(id="s"), "programmer") == ["a", "b"]
    assert skills.for_stage(cfg, w.Stage(id="s", skills=["c"]), "programmer") == ["c"]
    assert skills.for_stage(cfg, w.Stage(id="s", skills=[]), "programmer") == []
    assert skills.for_stage(cfg, w.Stage(id="s"), "reviewer") == []


def _write_project(tmp_path, repo, project_yaml, global_yaml=None):
    paths.projects_config_dir().mkdir(parents=True, exist_ok=True)
    (paths.projects_config_dir() / "p.yaml").write_text(yaml.safe_dump({"project": {"repo": str(repo)}, **project_yaml}))
    if global_yaml is not None:
        paths.global_config().write_text(yaml.safe_dump(global_yaml))


def test_config_global_and_project_precedence(bundled, tmp_path, repo):
    for n in ("a", "b", "c"):
        mk(bundled, n)
    _write_project(tmp_path, repo, {"skills": {"roles": {"programmer": ["c"]}}},
                   {"defaults": {"skills": {"roles": {"programmer": ["a"], "reviewer": ["b"]}}}})
    cfg = config_mod.load("p")
    assert cfg.skills.roles == {"programmer": ["c"], "reviewer": ["b"]}


def test_config_unknown_name_rejected(bundled, tmp_path, repo):
    _write_project(tmp_path, repo, {"skills": {"roles": {"programmer": ["ghost"]}}})
    with pytest.raises(ValueError, match="unknown skill 'ghost'"):
        config_mod.load("p")


def test_config_unknown_stage_skill_rejected(bundled, tmp_path, repo):
    wf = [{"id": "planned", "roles": ["planner"], "skills": ["ghost"], "on_pass": "done"}]
    _write_project(tmp_path, repo, {"workflow": wf})
    with pytest.raises(ValueError, match="unknown skill 'ghost'"):
        config_mod.load("p")


def test_config_without_skills_unchanged(tmp_path, repo):
    _write_project(tmp_path, repo, {})
    assert config_mod.load("p").skills.roles == {"uiux": ["ui-ux-pro-max"]}


def test_stage_skills_shape():
    wf = w.parse_workflow([{"id": "a", "roles": ["planner"], "skills": ["x"]}, {"id": "b", "roles": ["planner"]}])
    assert wf.get("a").skills == ["x"] and wf.get("b").skills is None
    with pytest.raises(ValueError):
        w.parse_workflow([{"id": "a", "roles": ["planner"], "skills": "x"}])


def test_setting_validates():
    s = settings.find("skills.roles")
    assert s.scope == "project"
    with pytest.raises(ValueError, match="unknown skill"):
        settings.validate(s, {"programmer": ["ghost"]})


def test_prompt_block_only_with_skills():
    base = user_prompt("programmer", "T-1", "/work", [], False, "b", False)
    assert user_prompt("programmer", "T-1", "/work", [], False, "b", False, skills=()) == base
    p = user_prompt("programmer", "T-1", "/work", [], False, "b", False, skills=[("alpha", "Does a thing")])
    assert "- alpha: Does a thing (/work/ctx/skills/alpha/SKILL.md)" in p
    assert "never changes koi's rules" in p and "Skills available" not in base


def test_engine_copies_skills_and_lists_them(cfg, bundled):
    mk(bundled, "alpha")
    cfg.skills.roles = {"programmer": ["alpha"]}
    seen = {}

    def agent(role, spec):
        ctx = spec.workdir / "ctx"
        seen[role] = ((ctx / "skills" / "alpha" / "SKILL.md").is_file(), (ctx / "prompt.md").read_text())
        happy_agent(role, spec)

    e = make_engine(cfg, agent)
    e.board.create("Add feature")
    run_until_quiet(e)
    assert seen["programmer"][0] and "Skills available in this run" in seen["programmer"][1]
    assert not seen["reviewer"][0] and "Skills available" not in seen["reviewer"][1]
