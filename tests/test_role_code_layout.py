"""The small-focused-files rule is in the default role prompts (T-354)."""
from pathlib import Path

from koi import prompts

ROLES = Path(prompts.__file__).resolve().parent / "roles"


def _t(name):
    return (ROLES / f"{name}.md").read_text()


def test_common_has_rule():
    assert "`code.max_file_lines`" in _t("_common")


def test_planner_programmer_uiux_have_rule():
    assert "new focused module" in _t("planner")
    for r in ("programmer", "uiux"):
        assert "one responsibility per file" in _t(r)
        assert "Decisions and why" in _t(r)


def test_reviewer_rule_and_hotfix_exception():
    t = _t("reviewer")
    assert "`code.max_file_lines`" in t and "hotfix" in t
    assert 'Use `docs` only when every blocking finding is about documentation' in t
