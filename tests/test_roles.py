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
