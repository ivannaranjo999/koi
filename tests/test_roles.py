"""Planner prompt rules that keep coding tickets small enough (T-086)."""
from koi import prompts


def test_planner_prompt_never_rates_coding_tickets_large():
    text = prompts.system_prompt("planner")
    assert "never large for a coding ticket" in text
    assert "A coding ticket (programmer or uiux) is never large" in text
    assert "koi stores a large coding ticket as medium" in text
    assert "about 15 agent turns" in text
    assert "one module plus its tests" in text
    assert "Sensitive work is still split" in text
    assert "a single big ticket is not allowed" in text
    assert "`complexity` is the rating of the coding ticket you plan: `small` or `medium`, never `large`." in text


def test_planner_prompt_keeps_risk_rules():
    text = prompts.system_prompt("planner")
    assert '"risk": "sensitive"' in text
    assert "Rate it at least **medium**" in text


def test_reading_rules_and_turn_budget_in_prompts():
    for role in ("programmer", "uiux", "reviewer", "tester", "planner"):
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
    assert {"planner", "programmer", "uiux", "reviewer", "tester", "security", "resolver"} <= set(roles)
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


def test_planner_prompt_plans_outside_repo_steps_as_human_actions():
    text = prompts.system_prompt("planner")
    assert "Outside-the-repo steps" in text
    assert "- [ ] Human: ..." in text
    assert "`human_actions`" in text
    assert "`setting` action on `work_branch`" in text
    assert "not a programmer ticket" in text


def test_role_prompts_carry_no_variable_data():
    # System prompts are cached: no dates or timestamps may appear in them
    # (example ticket ids such as T-012 are fixed text and are allowed).
    import re
    pattern = re.compile(r"\d{4}-\d{2}-\d{2}")
    for role in prompts.builtin_roles():
        assert not pattern.search(prompts.system_prompt(role)), role


def test_ui_roles_check_screens_with_koi_shot():
    # T-185: uiux and tester take screenshots with koi-shot, desktop and phone widths, saved in out/shots/
    for role in ("uiux", "tester"):
        text = prompts.system_prompt(role)
        assert "koi-shot URL --size 1280x800" in text, role
        assert "koi-shot URL --size 390x844" in text, role
        assert "`--locale`" in text, role
        assert "out/shots/" in text, role
        assert "`--no-browser`" in text, role
        assert "Never say \"no browser available\" when `koi-shot` exists" in text, role


def test_reviewer_and_planner_use_screenshots_not_human_actions():
    reviewer = prompts.system_prompt("reviewer")
    assert "`out/shots/`" in reviewer
    assert "a missing screenshot alone is not a reason to request changes" in reviewer
    planner = prompts.system_prompt("planner")
    assert "`koi-shot`" in planner
    assert "Never plan \"no browser available\" as a human action when `koi-shot` exists" in planner


def test_roles_carry_the_runtimes_rule():
    for role in ("planner", "programmer", "reviewer", "tester"):
        assert "Runtimes" in prompts.system_prompt(role), role
    assert "## Runtimes this change affects" in prompts.system_prompt("planner")
