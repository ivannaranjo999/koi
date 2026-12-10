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
