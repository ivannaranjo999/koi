"""Role prompts: built-in bytes unchanged, project overrides and custom roles, multi-role prompts, name checks (T-088)."""
from pathlib import Path

import pytest

from koi import prompts
from koi.config import ROLES

BUILTIN = Path(prompts.__file__).resolve().parent / "roles"


def _builtin_bytes(role: str) -> str:
    """What a single built-in role has always produced: _common.md, a blank line, the role file."""
    common = (BUILTIN / "_common.md").read_text().rstrip()
    if role == "resolver":
        return (BUILTIN / "resolver.md").read_text()
    return common + "\n\n" + (BUILTIN / f"{role}.md").read_text()


@pytest.mark.parametrize("role", ROLES)
def test_builtin_only_prompt_bytes_are_unchanged(role):
    assert prompts.system_prompt(role) == _builtin_bytes(role)
    assert prompts.system_prompt(role, None) == _builtin_bytes(role)


def test_security_is_a_builtin_reviewer_with_reviewer_contract():
    text = prompts.system_prompt("security")
    assert "# Role: security reviewer" in text
    assert '"verdict": "approve"' in text and '"verdict": "changes_requested"' in text
    assert "`ctx/diff.patch`" in text
    assert "**Brain update:**" in text
    assert prompts.builtin_roles().count("security") == 1


def test_project_override_wins_over_builtin(tmp_path):
    (tmp_path / "reviewer.md").write_text("# my reviewer\n")
    text = prompts.system_prompt("reviewer", tmp_path)
    assert text == _builtin_bytes("reviewer").replace((BUILTIN / "reviewer.md").read_text(), "# my reviewer\n")
    assert prompts.role_text("reviewer", tmp_path) == "# my reviewer\n"
    assert prompts.role_kind("reviewer", tmp_path) == "override"


def test_custom_role_works_without_builtin(tmp_path):
    (tmp_path / "docs-writer.md").write_text("# Role: docs writer\n\nWrite docs.\n")
    assert prompts.role_kind("docs-writer", tmp_path) == "custom"
    text = prompts.system_prompt("docs-writer", tmp_path)
    assert text == (BUILTIN / "_common.md").read_text().rstrip() + "\n\n# Role: docs writer\n\nWrite docs.\n"


def test_several_roles_concatenate_in_order_with_fixed_separator(tmp_path):
    (tmp_path / "alpha.md").write_text("ALPHA RULES\n")
    first = prompts.system_prompt(["alpha", "tester"], tmp_path)
    again = prompts.system_prompt(["alpha", "tester"], tmp_path)
    assert first == again  # byte-stable
    common = (BUILTIN / "_common.md").read_text().rstrip()
    assert first == common + "\n\n" + "ALPHA RULES" + prompts.ROLE_SEPARATOR + \
        (BUILTIN / "tester.md").read_text().rstrip() + "\n"
    reverse = prompts.system_prompt(["tester", "alpha"], tmp_path)
    assert reverse.index("ALPHA RULES") > reverse.index("# Role: tester")


def test_list_of_one_role_is_the_same_prompt_as_the_string(tmp_path):
    assert prompts.system_prompt(["reviewer"]).rstrip() == prompts.system_prompt("reviewer").rstrip()


def test_unknown_role_is_a_clear_error(tmp_path):
    with pytest.raises(ValueError, match="unknown role 'nope'.*built-in roles are"):
        prompts.system_prompt("nope", tmp_path)
    with pytest.raises(ValueError, match="unknown role 'nope'"):
        prompts.role_text("nope")


@pytest.mark.parametrize("bad", ["../evil", "a/b", "..", ".", "", "_common", "x.y", "/abs", "a b"])
def test_path_like_role_names_are_rejected(bad, tmp_path):
    with pytest.raises(ValueError, match="bad role name"):
        prompts.check_role_name(bad)
    with pytest.raises(ValueError, match="bad role name"):
        prompts.role_text(bad, tmp_path)


def test_resolver_cannot_be_combined(tmp_path):
    with pytest.raises(ValueError, match="resolver cannot be combined"):
        prompts.system_prompt(["resolver", "reviewer"])
    with pytest.raises(ValueError, match="at least one role"):
        prompts.system_prompt([])


def test_list_roles_marks_built_in_override_and_custom(tmp_path):
    (tmp_path / "reviewer.md").write_text("x")
    (tmp_path / "mine.md").write_text("y")
    (tmp_path / "bad name.md").write_text("z")  # not a role name: ignored
    rows = dict(prompts.list_roles(tmp_path))
    assert rows["reviewer"] == "override" and rows["mine"] == "custom" and rows["security"] == "built-in"
    assert "bad name" not in rows and "_common" not in rows
    assert dict(prompts.list_roles(None))["tester"] == "built-in"


def _up(**kw):
    return prompts.user_prompt("programmer", "T-1", "/work", [], True, "b", False, **kw)


def test_user_prompt_browser_line_for_true_false_none():
    assert "has `koi-shot`" in _up(browser=True)
    off = _up(browser=False)
    assert "no `koi-shot`" in off and "human action" in off
    assert "koi-shot" not in _up() and _up(browser=None) == _up()


def test_engine_browser_flag(monkeypatch):
    from types import SimpleNamespace
    from koi import lifecycle
    from koi.engine import Engine
    e = SimpleNamespace(runner=SimpleNamespace(kind="docker"), cfg=SimpleNamespace(runner=SimpleNamespace(image="i")))
    monkeypatch.setattr(lifecycle, "image_state", lambda image: {"exists": True, "stale": False, "browser": True})
    assert Engine._image_browser(e) is True
    monkeypatch.setattr(lifecycle, "image_state", lambda image: {"exists": True, "stale": False, "browser": False})
    assert Engine._image_browser(e) is False  # image exists, built without koi-shot
    # image missing / docker unavailable: unknown, so the prompt says nothing
    monkeypatch.setattr(lifecycle, "image_state", lambda image: {"exists": False, "stale": False, "browser": False})
    assert Engine._image_browser(e) is None
    e.runner.kind = "local"
    monkeypatch.setattr(lifecycle, "image_state", lambda image: {"exists": True, "stale": False, "browser": True})
    assert Engine._image_browser(e) is None
    e.runner.kind = "docker"
    monkeypatch.setattr(lifecycle, "image_state", lambda image: 1 / 0)
    assert Engine._image_browser(e) is None


def test_turn_budget_asks_for_a_progress_note_and_marks_continued_runs():
    base = dict(role="programmer", ticket_id="T-1", root="/work", handoffs=[], has_summary=False,
                branch="b", has_diff=False, max_turns=30)
    p = prompts.user_prompt(**base)
    assert "You have 30 turns" in p and "last 2 turns" in p and "progress note" in p
    assert "continued run" not in p
    assert "continued run" in prompts.user_prompt(**base, continued=True)
