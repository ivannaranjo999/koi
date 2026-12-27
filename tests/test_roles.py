"""Planner prompt rules that keep coding tickets small enough (T-086)."""
from koi import prompts


def test_builder_prompt_rates_split_parts_small_or_medium():
    text = prompts.system_prompt("builder")
    assert "rated `small` or `medium`" in text and "never large for a coding ticket" in text
    assert "about 15 agent turns" in text and "one module plus its tests" in text
    assert "at least medium with `risk: sensitive`" in text


def test_reading_rules_and_turn_budget_in_prompts():
    for role in ("programmer", "uiux", "reviewer", "builder"):
        text = prompts.system_prompt(role)
        assert "Read files by line range or grep, never whole large files" in text
        assert "`-q` and pipe through `| tail`" in text
        assert "At 80% of it stop new work" in text


def test_user_prompt_states_turn_budget():
    kw = dict(role="programmer", ticket_id="T-1", root="/r", handoffs=[], has_summary=False, branch="b",
              has_diff=False)
    text = prompts.user_prompt(**kw, max_turns=30)
    assert "You have 30 turns. At turn 24 stop new work" in text
    assert "handoff.md (Done / Not done / next step) and result.json" in text
    assert "turns." not in prompts.user_prompt(**kw)


def test_every_builtin_role_mentions_human_actions():
    roles = prompts.builtin_roles()
    assert {"builder", "programmer", "uiux", "reviewer", "resolver"} <= set(roles)
    for role in roles:
        assert "human_actions" in prompts.system_prompt(role), role


def test_human_actions_prompt_documents_the_fields_koi_reads():
    from koi import human_actions
    text = prompts.system_prompt("programmer")
    for field in ("what", "why", "how", "blocking", "setting", "name"):
        assert f'"{field}"' in text
    item = {"what": "x", "why": "y", "how": "z", "blocking": True,
            "setting": {"scope": "global", "key": "k", "value": "v"}}
    out = human_actions.normalize([item], "programmer")[0]
    assert out["setting"] == {"scope": "global", "key": "k", "value": "v"}
    assert out["blocking"] is True
    item["setting"] = {"scope": "project", "name": "p", "key": "work_branch", "value": "koi/dev"}
    out = human_actions.normalize([item], "programmer")[0]
    assert out["setting"]["name"] == "p"


def test_role_prompts_carry_no_variable_data():
    # System prompts are cached: no dates or timestamps may appear in them
    # (example ticket ids such as T-012 are fixed text and are allowed).
    import re
    pattern = re.compile(r"\d{4}-\d{2}-\d{2}")
    for role in prompts.builtin_roles():
        assert not pattern.search(prompts.system_prompt(role)), role


def test_ui_roles_check_screens_with_koi_shot():
    # T-185: uiux takes screenshots with koi-shot, desktop and phone widths, saved in out/shots/
    for role in ("uiux",):
        text = prompts.system_prompt(role)
        assert "koi-shot URL --size 1280x800" in text, role
        assert "koi-shot URL --size 390x844" in text, role
        assert "`--locale`" in text, role
        assert "out/shots/" in text, role
        assert "`--no-browser`" in text, role
        assert "Never say \"no browser available\" when `koi-shot` exists" in text, role


def test_reviewer_and_builder_use_screenshots_not_human_actions():
    reviewer = prompts.system_prompt("reviewer")
    assert "`out/shots/`" in reviewer
    assert "a missing screenshot alone is not a reason to request changes" in reviewer
    builder = prompts.system_prompt("builder")
    assert "`koi-shot`" in builder
    assert "Never plan \"no browser available\" as a human action when `koi-shot` exists" in builder


def test_roles_carry_the_runtimes_rule():
    for role in ("builder", "programmer", "reviewer"):
        assert "Runtimes" in prompts.system_prompt(role), role
    assert "## Runtimes this change affects" in prompts.system_prompt("builder")
