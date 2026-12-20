"""Dashboard Skills section (T-245): GET /api/skills and /api/projects/<n>/skills; POST /api/skills/roles (or
/api/projects/<n>/skills/roles) sets one role's list, like `koi skills assign`. No network, no browser."""

from koi.web.assets import page_source
import json
import pathlib
import re
import shutil
import subprocess

import pytest

from koi import config as config_mod, paths, settings
from test_supervisor_web import call, home, web  # noqa: F401  (fixtures)

PAGE = pathlib.Path(__file__).resolve().parents[1] / "src/koi/web/static/index.html"


def post(web, path, body):
    status, text = call(web + path, body)
    return status, json.loads(text)


def get(web, path):
    status, text = call(web + path)
    return status, json.loads(text)


def role(view, name):
    return next(r for r in view["roles"] if r["name"] == name)


def test_machine_view_lists_bundled_skills_and_roles(web):
    status, d = get(web, "/api/skills")
    assert status == 200 and d["scope"] == "global" and d["project"] is None
    by = {s["name"]: s for s in d["skills"]}
    assert by["ui-ux-pro-max"]["source"] == "bundled" and by["ui-ux-pro-max"]["approx_tokens"] > 0
    assert by["ui-ux-pro-max"]["description"]
    assert role(d, "uiux")["skills"] == ["ui-ux-pro-max"]
    assert d["own"] == {} and d["unknown"] == [] and d["problems"] == []


def test_fresh_install_shows_the_bundled_default_the_runtime_uses(web):
    # No skills.roles in the file: runs still get ui-ux-pro-max for uiux, so the section must show it (not "no skills").
    d = get(web, "/api/skills")[1]
    uiux = role(d, "uiux")
    assert uiux["skills"] == ["ui-ux-pro-max"] and uiux["set_here"] is False and uiux["inherited"] is None
    assert d["own"] == {}
    assert config_mod._build_skills(None).roles == {"uiux": ["ui-ux-pro-max"]}  # the runtime agrees with the view


def test_fresh_install_project_inherits_the_bundled_default(web):
    uiux = role(get(web, "/api/projects/webby/skills")[1], "uiux")
    assert uiux["skills"] == ["ui-ux-pro-max"] and uiux["set_here"] is False and uiux["inherited"] == ["ui-ux-pro-max"]


def test_explicit_empty_uiux_shows_none(web):
    status, body = post(web, "/api/skills/roles", {"role": "uiux", "skills": []})
    assert status == 200 and body["changed"]
    assert settings.get("global_default", None, "skills.roles")["value"] == {"uiux": []}
    uiux = role(get(web, "/api/skills")[1], "uiux")
    assert uiux["skills"] == [] and uiux["set_here"] is True
    assert role(get(web, "/api/projects/webby/skills")[1], "uiux")["inherited"] == []


def test_body_without_skills_or_clear_is_refused_not_a_clear(web):
    post(web, "/api/skills/roles", {"role": "reviewer", "skills": ["ui-ux-pro-max"]})
    assert post(web, "/api/skills/roles", {"role": "reviewer"})[0] == 400
    assert post(web, "/api/skills/roles", {"role": "reviewer", "skills": None})[0] == 400
    assert role(get(web, "/api/skills")[1], "reviewer")["skills"] == ["ui-ux-pro-max"]


def test_user_skill_and_broken_folder_are_listed(web):
    good = paths.skills_dir() / "my-skill"
    good.mkdir(parents=True)
    (good / "SKILL.md").write_text("---\nname: my-skill\ndescription: Does a thing.\n---\n")
    (paths.skills_dir() / "broken").mkdir()  # no SKILL.md
    d = get(web, "/api/skills")[1]
    mine = next(s for s in d["skills"] if s["name"] == "my-skill")
    assert mine["source"] == "user" and mine["description"] == "Does a thing."
    assert not any(s["name"] == "broken" for s in d["skills"])
    assert any("broken" in p and "SKILL.md" in p for p in d["problems"])


def test_machine_assignment_is_written_and_shown(web):
    status, body = post(web, "/api/skills/roles", {"role": "programmer", "skills": ["ui-ux-pro-max"]})
    assert status == 200 and body["changed"]
    assert settings.get("global_default", None, "skills.roles")["value"] == {"programmer": ["ui-ux-pro-max"]}
    d = get(web, "/api/skills")[1]
    assert d["own"] == {"programmer": ["ui-ux-pro-max"]}
    assert role(d, "programmer")["skills"] == ["ui-ux-pro-max"] and role(d, "programmer")["set_here"]


def test_same_assignment_twice_is_no_change(web):
    post(web, "/api/skills/roles", {"role": "programmer", "skills": ["ui-ux-pro-max"]})
    status, body = post(web, "/api/skills/roles", {"role": "programmer", "skills": ["ui-ux-pro-max"]})
    assert status == 200 and body["changed"] is False


def test_unknown_skill_or_role_is_refused_and_nothing_written(web):
    status, body = post(web, "/api/skills/roles", {"role": "programmer", "skills": ["nope"]})
    assert status == 400 and "unknown skill" in body["error"]
    assert post(web, "/api/skills/roles", {"role": "../x", "skills": []})[0] == 400
    assert post(web, "/api/skills/roles", {"role": "programmer", "skills": "ui-ux-pro-max"})[0] == 400
    assert get(web, "/api/skills")[1]["own"] == {}


def test_clear_removes_the_role_and_empty_map_disappears(web):
    post(web, "/api/skills/roles", {"role": "reviewer", "skills": ["ui-ux-pro-max"]})
    status, body = post(web, "/api/skills/roles", {"role": "reviewer", "clear": True})
    assert status == 200 and body["changed"]
    assert get(web, "/api/skills")[1]["own"] == {}
    assert "reviewer" not in settings._read("global_default", None)  # the key is gone from the file


def test_project_list_replaces_machine_list_per_role(web):
    post(web, "/api/skills/roles", {"role": "uiux", "skills": ["ui-ux-pro-max"]})
    status, body = post(web, "/api/projects/webby/skills/roles", {"role": "reviewer", "skills": ["ui-ux-pro-max"]})
    assert status == 200 and body["changed"]
    d = get(web, "/api/projects/webby/skills")[1]
    assert d["scope"] == "project" and d["project"] == "webby" and d["own"] == {"reviewer": ["ui-ux-pro-max"]}
    uiux = role(d, "uiux")
    assert uiux["skills"] == ["ui-ux-pro-max"] and uiux["set_here"] is False and uiux["inherited"] == ["ui-ux-pro-max"]
    assert role(d, "reviewer")["set_here"] is True


def test_project_empty_list_overrides_machine_wide_for_that_role(web):
    post(web, "/api/skills/roles", {"role": "uiux", "skills": ["ui-ux-pro-max"]})
    post(web, "/api/projects/webby/skills/roles", {"role": "uiux", "skills": []})
    uiux = role(get(web, "/api/projects/webby/skills")[1], "uiux")
    assert uiux["skills"] == [] and uiux["set_here"] and uiux["inherited"] == ["ui-ux-pro-max"]


def test_project_clear_follows_machine_wide_again(web):
    post(web, "/api/skills/roles", {"role": "uiux", "skills": ["ui-ux-pro-max"]})
    post(web, "/api/projects/webby/skills/roles", {"role": "uiux", "skills": []})
    post(web, "/api/projects/webby/skills/roles", {"role": "uiux", "clear": True})
    uiux = role(get(web, "/api/projects/webby/skills")[1], "uiux")
    assert uiux["skills"] == ["ui-ux-pro-max"] and uiux["set_here"] is False


def test_unknown_project_is_404(web):
    assert call(web + "/api/projects/nope/skills")[0] == 404
    assert post(web, "/api/projects/nope/skills/roles", {"role": "uiux", "skills": []})[0] == 404


def test_assigned_but_missing_name_is_reported_not_hidden(web):
    folder = paths.skills_dir() / "temp"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text("---\nname: temp\ndescription: Temporary.\n---\n")
    assert post(web, "/api/projects/webby/skills/roles", {"role": "reviewer", "skills": ["temp"]})[0] == 200
    shutil.rmtree(folder)
    d = get(web, "/api/projects/webby/skills")[1]
    assert d["unknown"] == ["temp"] and role(d, "reviewer")["skills"] == ["temp"]


def test_page_renders_skills_section_not_a_generic_map_field():
    html = page_source()
    assert "function skillsSection()" in html and 'g.id==="skills"' in html
    section = html.split("function skillsSection()")[1].split("// ---- Phone access")[0]
    assert "data-key" not in section  # the generic Save only collects data-key fields
    assert "/api/skills/roles" in html


@pytest.mark.skipif(shutil.which("node") is None, reason="node is needed for the page syntax check")
def test_page_script_parses(tmp_path):
    scripts = re.findall(r"<script>(.*?)</script>", page_source(), re.S)
    f = tmp_path / "page.js"
    f.write_text(max(scripts, key=len))
    r = subprocess.run(["node", "--check", str(f)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-800:]
