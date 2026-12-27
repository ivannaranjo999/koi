"""The design guide in the prompt of tickets that change a user interface (T-560)."""

import re
import tomllib
from pathlib import Path

import pytest

from koi import paths, settings, skills, ui_work, workflow
from koi.board import Ticket
from koi.prompts import user_prompt

from conftest import write_result
from engine_helpers import happy_agent, make_engine, run_until_quiet

ROOT = Path(__file__).resolve().parent.parent
MARK = "<design_guide>"


def ticket(title="Job", goal="Do it", **meta):
    return Ticket(Path("T-1.md"), {"id": "T-1", "title": title, **meta}, f"\n## Goal\n{goal}\n\n## Plan\nthe dashboard css\n")


@pytest.mark.parametrize("meta", [
    {"role": "uiux"},
    {"role": "programmer", "then_roles": ["uiux"]},
    {"role": "programmer", "design": True, "touches": ["src/app.py"]},
    {"role": "builder", "touches": ["src/app.py", "web/static/css/board.css"]},
    {"touches": ["src/Button.TSX"]},
    {"touches": ["web/static/css/*"]},
    {"touches": "web/index.html"},
])
def test_ui_by_role_or_files(meta):
    assert ui_work.is_ui(ticket(**meta))


@pytest.mark.parametrize("touches", [
    ["src/app.py"], ["src/css_parser.py"], ["tests/fixtures/page.html"], ["src/Button.test.tsx"], ["docs/roles.md"]])
def test_files_decide_before_words(touches):
    assert not ui_work.is_ui(ticket("New look for the dashboard", touches=touches))


@pytest.mark.parametrize("text", [
    "New look for the dashboard", "Add a dark mode", "Dark-mode colours", "Redesign the start page", "Bigger fonts",
    "Fix the layout on phones", "The user interface is crowded", "UI: align the buttons", "Move the CSS into tokens",
    "Build a landing page.", "Restyling the header", "A calmer color scheme"])
def test_ui_words(text):
    assert ui_work.is_ui(ticket(text))
    assert ui_work.is_ui(ticket(goal=text))


@pytest.mark.parametrize("text", [
    "Look up the ticket by number", "Record the design decision", "Set the page size of the API", "Design the retry queue",
    "Change the file layout of the runs folder", "Migrate the on-disk layout", "Crash in dashboard.py", "Run src/ui/build",
    "Rename ui-check", "Require a build id", "The fontconfig package is missing", "Guide for new users",
    "Views only render the text", "Add a colour name to the log", "Make the theme of the release notes clear"])
def test_no_false_hits(text):
    assert not ui_work.is_ui(ticket(text, text))


def test_only_title_and_goal_are_read():
    assert not ui_work.is_ui(ticket())  # its Plan names the dashboard and css


def test_guide_is_the_skill_without_front_matter():
    text = ui_work.design_guide()
    assert text.startswith("# Frontend Design") and "license:" not in text
    assert (ui_work.BUNDLED / "SKILL.md").read_text().rstrip().endswith(text)
    assert skills.discover() == {}  # not a skill that can be assigned


def test_docs_name_the_real_size():
    kb, tokens = re.search(r"([\d.]+) KB or about ([\d,]+) tokens", (ROOT / "docs" / "roles.md").read_text()).groups()
    size = len(ui_work.design_guide().encode())
    assert float(kb) == round(size / 1000, 1) and int(tokens.replace(",", "")) == round(size / 4, -2)


def test_licence_and_notice_ship():
    data = tomllib.loads((ROOT / "pyproject.toml").read_text())
    assert "skills/frontend-design/*" in data["tool"]["setuptools"]["package-data"]["koi"]
    assert "NOTICE" in data["project"]["license-files"]
    assert "Apache License" in (ui_work.BUNDLED / "LICENSE.txt").read_text()
    assert "src/koi/skills/frontend-design/" in (ROOT / "NOTICE").read_text()


def own_skill(text="---\nname: frontend-design\ndescription: Ours\n---\nUse our brand.\n"):
    folder = paths.skills_dir() / ui_work.GUIDE
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text(text)


def test_own_skill_replaces_the_guide():
    own_skill()
    assert ui_work.design_guide() == "Use our brand."


def test_empty_own_skill_falls_back():
    own_skill("---\nname: frontend-design\n---\n")
    assert ui_work.design_guide().startswith("# Frontend Design")


def test_prompt_is_the_same_without_a_guide():
    args = ("builder", "T-1", "/work", [], False, "b", False)
    base, guided = user_prompt(*args), user_prompt(*args, design_guide="Be bold.")
    assert user_prompt(*args, design_guide="") == base and MARK not in base
    start, end = guided.index("\nThis ticket changes a user interface."), guided.index("</design_guide>\n")
    assert guided[:start] + guided[end + len("</design_guide>\n"):] == base
    assert "Be bold." in guided[start:end]


# ------------------------------------------------------------------ the prompts the engine writes
def prompts_of(cfg, title="Job", ticks=12, **meta):
    """role -> prompt.md of its first run."""
    seen = {}

    def agent(role, spec):
        seen.setdefault(role, (spec.workdir / "ctx" / "prompt.md").read_text())
        happy_agent("programmer" if role in ("builder", "uiux") else role, spec)
        if role == "reviewer":
            write_result(spec, {"status": "success", "verdict": "approve", "summary": "ok"})

    e = make_engine(cfg, agent)
    t = e.board.create(title)
    if meta:
        e.board.update(t.id, **meta)
    run_until_quiet(e, ticks)
    return seen


@pytest.mark.parametrize("name", workflow.PRESETS)
def test_every_preset_guides_only_the_coding_runs(cfg, name):
    cfg.workflow = workflow.preset(name)
    seen = prompts_of(cfg, "New look for the dashboard")
    coding = set(seen) & set(workflow.BUILD_ROLES)
    assert coding, f"no coding run in {name}: {sorted(seen)}"
    assert {r for r, p in seen.items() if MARK in p} == coding


def test_uiux_ticket(cfg):
    cfg.workflow = workflow.preset("default")
    seen = prompts_of(cfg, status="planned", role="uiux")
    assert MARK in seen["uiux"] and MARK not in seen["reviewer"]


def test_builder_ticket_with_css(cfg):
    cfg.workflow = workflow.preset("default")
    assert MARK in prompts_of(cfg, touches=["site/main.css"])["builder"]


def test_not_for_other_tickets_or_switched_off(cfg):
    cfg.workflow = workflow.preset("default")
    assert MARK not in prompts_of(cfg)["builder"]
    cfg.skills.design_guide = False
    assert MARK not in prompts_of(cfg, "New look for the dashboard")["builder"]


def test_assigned_own_skill_is_not_listed_twice(cfg):
    own_skill()
    cfg.workflow = workflow.preset("default")
    cfg.skills.roles = {"builder": [ui_work.GUIDE]}
    ui = prompts_of(cfg, "New look for the dashboard")["builder"]
    assert "Use our brand." in ui and "Skills available" not in ui
    other = prompts_of(cfg)["builder"]
    assert MARK not in other and "- frontend-design: Ours" in other


def test_broken_guide_never_stops_a_run(cfg, monkeypatch):
    def broken():
        raise OSError("gone")

    monkeypatch.setattr(ui_work, "design_guide", broken)
    cfg.workflow = workflow.preset("default")
    assert MARK not in prompts_of(cfg, "New look for the dashboard")["builder"]


def test_setting():
    s = settings.find("skills.design_guide")
    assert s.type == "bool" and s.default is True
