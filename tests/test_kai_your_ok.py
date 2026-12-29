"""kAI knows the step "Your OK" for design changes: the question at setup, on and off later (T-568). No Docker."""
import re

import pytest

from conftest import git
from koi import cli, config as config_mod, projects
from koi.kai import home, setup
from koi.workflow import preset


@pytest.fixture
def blank(tmp_path, monkeypatch):
    """An empty repository registered as `demo`, seen from kAI's container."""
    folder = tmp_path / "demo"
    folder.mkdir()
    git("init", "-q", "-b", "trunk", cwd=folder)
    projects.init_project(folder, "demo")
    monkeypatch.setenv("KOI_KAI", "1")
    return folder


def test_the_setup_prompt_asks_about_design_changes_only_with_a_ui(blank):
    for text in (setup.opening_prompt("demo", blank), setup.idea_prompt("demo", blank, "a shop", "T-1")):
        step = " ".join(text.split("- Design changes: ")[1].split("\n- ")[0].split())
        assert step.startswith("only if the project has a UI")
        assert "Do you want to see design changes before they merge?" in step and "Default no" in step
        assert "wait for the human's OK" in step and "No, or no UI: change nothing" in step
        assert step.index("set workflow design --dry-run`") < step.index("after the human's yes") < step.index("set workflow design`")


def test_nothing_that_exists_is_said_to_come_later():
    for path in (setup.PROMPT, home.BRIEF):
        assert not re.search(r"coming later|later stage|not yet|come later", path.read_text(), re.I), path.name


def test_the_brief_turns_your_ok_on_and_off(blank):
    section = home.BRIEF.read_text().split('"Your OK" for design changes:')[1].split("\n\n")[0]
    on, off = re.findall(r"`koi (-p NAME set workflow \w+)`", section)
    for command, name in ((on, "design"), (off, "default")):
        assert cli.main(command.replace("NAME", "demo").split()) == 0
        assert config_mod.load("demo").workflow == preset(name)
    assert "custom" in section and "approve stage" in section
