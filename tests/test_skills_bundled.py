import subprocess
import sys
from pathlib import Path

from koi import config, skills

SKILL = Path(skills.bundled_dir()) / "ui-ux-pro-max"


def test_bundled_skill_valid_and_licensed():
    assert skills.validate("ui-ux-pro-max") == []
    assert "ui-ux-pro-max" in skills.discover()
    assert (SKILL / "LICENSE").read_text().startswith("MIT License")
    assert list(SKILL.glob("data/*.csv"))
    notice = (Path(__file__).resolve().parents[1] / "NOTICE").read_text()
    assert "a38d04c3d5c298c851dbe5e6ee1965ee3de42cb5" in notice and "v2.15.0" in notice


def test_skill_md_paths_relative_to_skill_folder():
    text = (SKILL / "SKILL.md").read_text()
    assert "CLAUDE_PLUGIN_ROOT" not in text and ".claude/skills" not in text
    assert "python scripts/search.py" in text
    assert "README" not in text


def test_scripts_offline_stdlib_only():
    for py in (SKILL / "scripts").glob("*.py"):
        text = py.read_text()
        for bad in ("import requests", "import urllib.request", "import http.client", "import socket"):
            assert bad not in text, (py.name, bad)


def test_search_runs_offline():
    r = subprocess.run([sys.executable, "-E", "-s", str(SKILL / "scripts" / "search.py"), "accessibility",
                        "--domain", "ux", "-n", "1"], capture_output=True, text=True, cwd="/", timeout=60)
    assert r.returncode == 0, r.stderr[-300:]
    assert "Found" in r.stdout


def test_default_assignment_only_uiux():
    s = config._build_skills({})
    assert s.roles == {"uiux": ["ui-ux-pro-max"]}
    assert "programmer" not in s.roles and "reviewer" not in s.roles
    assert config._build_skills({"roles": {"uiux": []}}).roles["uiux"] == []
    assert config._build_skills({"roles": {"reviewer": ["ui-ux-pro-max"]}}).roles["uiux"] == ["ui-ux-pro-max"]
