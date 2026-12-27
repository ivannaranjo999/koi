"""builder and diffreview role prompts (T-411)."""
from koi import prompts


def test_builder_and_diffreview_are_listed():
    names = prompts.builtin_names() if hasattr(prompts, "builtin_names") else [n for n, _ in prompts.list_roles(None)]
    assert "builder" in names and "diffreview" in names


def test_builder_prompt_loads_with_common():
    text = prompts.system_prompt("builder")
    assert "# Role: builder" in text
    assert "out/tickets" in text and "result.json" in text
    assert "handoff.md" in text and "koi-shot" in text and "git diff" in text
    assert "At 80%" in text


def test_coding_prompts_say_when_to_mark_a_design_change():
    for role in ("builder", "programmer"):
        assert '"design": true' in prompts.system_prompt(role), role


def test_diffreview_follows_reviewer():
    text = prompts.system_prompt(["reviewer", "diffreview"])
    assert text.index("# Role: reviewer") < text.index("# Add-on: diff review")
    assert "ctx/diff.patch" in text and "blocking_kind" in text


def test_prompts_are_short_and_stable():
    for name in ("builder", "diffreview"):
        body = (prompts.PACKAGE_ROLES / f"{name}.md").read_text()
        assert len(body.splitlines()) < 120
        assert "T-4" not in body and "2026" not in body
