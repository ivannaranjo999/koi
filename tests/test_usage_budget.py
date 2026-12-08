import datetime as dt
from zoneinfo import ZoneInfo

from koi import usage
from koi.budget import ApiBudget, SubscriptionBudget
from koi.store import Store

MADRID = ZoneInfo("Europe/Madrid")
NOW = dt.datetime(2026, 12, 8, 12, 0, tzinfo=MADRID)

SAMPLE = """You are currently using your subscription to power your Claude Code usage

Current session: 63% used · resets Dec 8, 3:10pm (Europe/Madrid)
Current week (all models): 75% used · resets Dec 8, 7pm (Europe/Madrid)

What's contributing to your usage?
Last 24h · 1129 requests · 2 sessions
  99%  Review sessions active over many hours
"""


def test_parse_real_sample():
    u = usage.parse(SAMPLE, NOW)
    assert u.subscription
    assert u.session.pct == 63
    assert u.session.resets == dt.datetime(2026, 12, 8, 15, 10, tzinfo=MADRID)
    assert u.weeks[0].pct == 75
    assert u.weeks[0].resets == dt.datetime(2026, 12, 8, 19, 0, tzinfo=MADRID)
    assert u.peak == 75


def test_parse_reset_variants():
    assert usage.parse_reset("3:10pm (Europe/Madrid)", NOW) == dt.datetime(2026, 12, 8, 15, 10, tzinfo=MADRID)
    assert usage.parse_reset("9am (Europe/Madrid)", NOW) == dt.datetime(2026, 12, 9, 9, 0, tzinfo=MADRID)
    assert usage.parse_reset("Jan 2, 12am (Europe/Madrid)", NOW.replace(month=12, day=30)).year == 2027
    assert usage.parse_reset("someday", NOW) is None
    assert usage.parse_reset("3pm (Not/AZone)", NOW) is None


def test_parse_unknown_text_is_none():
    assert usage.parse("API usage billing\nnothing here", NOW) is None


def _sub(cfg, tmp_path, session, week):
    text = (f"using your subscription\nCurrent session: {session}% used · resets 3:10pm (Europe/Madrid)\n"
            f"Current week (all models): {week}% used · resets Dec 9, 7pm (Europe/Madrid)\n")
    return SubscriptionBudget(cfg, Store(tmp_path / "db.sqlite"), fetch=lambda: usage.parse(text, NOW))


def test_subscription_gate_bands(cfg, tmp_path):
    cfg.billing.max_parallel = 3
    assert _sub(cfg, tmp_path, 10, 20).gate().allowed == 3
    assert _sub(cfg, tmp_path, 55, 20).gate().allowed == 1  # slow band: 50%..70%
    gate = _sub(cfg, tmp_path, 40, 71).gate()  # weekly over the 70% line
    assert gate.allowed == 0
    assert gate.resume_at == dt.datetime(2026, 12, 9, 19, 0, tzinfo=MADRID)


def test_subscription_unknown_usage_is_cautious(cfg, tmp_path):
    b = SubscriptionBudget(cfg, Store(tmp_path / "db.sqlite"), fetch=lambda: None)
    assert b.gate().allowed == 1


def test_api_caps(cfg, tmp_path):
    cfg.billing.mode = "api"
    cfg.billing.per_day_usd = 1.0
    cfg.billing.per_ticket_usd = 0.5
    store = Store(tmp_path / "db.sqlite")
    b = ApiBudget(cfg, store)
    assert b.gate().allowed == cfg.billing.max_parallel
    rid = store.add_run("T-001", "programmer", "sonnet")
    store.update_run(rid, cost_usd=0.6)
    assert b.ticket_over_budget("T-001")
    assert b.run_budget_usd("T-002") == 0.5
    rid = store.add_run("T-002", "programmer", "sonnet")
    store.update_run(rid, cost_usd=0.5)
    gate = b.gate()
    assert gate.allowed == 0 and "daily cap" in gate.reason


def test_usage_env_drops_credentials():
    env = usage.usage_env({"PATH": "/bin", "CLAUDE_CODE_OAUTH_TOKEN": "x", "ANTHROPIC_API_KEY": "y", "HOME": "/h"})
    assert env == {"PATH": "/bin", "HOME": "/h"}


def test_token_mode_output_is_not_mistaken_for_usage():
    text = "Estimated cost:        $0.0000\nUsage:                 0 input, 0 output, 0 cache read, 0 cache write\n"
    assert usage.parse(text, NOW) is None
