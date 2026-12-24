import urllib.error

import pytest

from koi import budget, usage
from koi.telegram import TelegramBot, parse
from test_engine import make_engine

CHAT = 42


class FakeTransport:
    def __init__(self):
        self.calls, self.updates, self.error = [], [], None

    def call(self, method, params, timeout):
        self.calls.append((method, dict(params)))
        if self.error:
            raise self.error
        if method == "getUpdates":
            ups, self.updates = self.updates, []
            return ups
        return {}

    def sent(self):
        return [p["text"] for m, p in self.calls if m == "sendMessage"]


NOW = 1_000_000.0


def msg(uid, text, chat=CHAT, date=NOW):
    return {"update_id": uid, "message": {"text": text, "chat": {"id": chat}, "date": date}}


@pytest.fixture
def env(cfg):
    e = make_engine(cfg, lambda *a: None)
    tr, clock = FakeTransport(), [NOW]
    e.bot = TelegramBot(e, [CHAT], tr, clock=lambda: clock[0])
    return e, tr, clock


def say(env, text):
    e, tr, _ = env
    tr.calls.clear()
    tr.updates = [msg(1, text)]
    e.bot.poll()
    return tr.sent()[0]


def test_parse():
    assert parse("/Status@koi_bot") == ("status", [])
    assert parse("/retry 3 fix the tests") == ("retry", ["3", "fix", "the", "tests"])
    assert parse("hello there") == ("hello", ["there"])


def test_status_goal_show(env):
    e = env[0]
    assert "koi · test" in say(env, "/status")
    assert "usage" in say(env, "/goal")
    assert "created" in say(env, "/goal build a thing")
    t = e.board.tickets()[0]
    assert t.title == "build a thing"
    assert "build a thing" in say(env, f"/show {t.id}")


def test_retry_done_pause_resume(env):
    e = env[0]
    t = e.board.create("x", status="needs_human")
    assert "planned" in say(env, f"/retry {t.id} fix the tests")
    assert e.board.get(t.id).status == "planned"
    assert "fix the tests" in e.board.get(t.id).body
    say(env, f"/pause {t.id}")
    assert e.board.get(t.id).status == "paused"
    say(env, f"/resume {t.id}")
    assert e.board.get(t.id).status == "planned"
    say(env, f"/done {t.id}")
    assert e.board.get(t.id).status == "done"
    say(env, "/pause")
    assert e.store.get("paused") == "1"
    say(env, "/resume")
    assert e.store.get("paused") is None


@pytest.mark.parametrize("cmd", ["retry", "resume", "pause", "done"])
def test_a_dropped_ticket_only_comes_back_with_undrop(env, cmd):
    e = env[0]
    t = e.board.create("x", status="dropped")
    assert f"koi undrop {t.id}" in say(env, f"/{cmd} {t.id}")
    assert e.board.get(t.id).status == "dropped"


def test_cost_usage_stop_help(env):
    e = env[0]
    assert "Cost since" in say(env, "/cost week")
    assert "usage:" in say(env, "/cost year")
    e.budget.usage = lambda: None
    assert "Could not read" in say(env, "/usage")
    assert "stopped 0 run(s)" in say(env, "/stop")
    assert e.store.get("paused") == "1"
    assert "/status" in say(env, "/help")
    assert "/status" in say(env, "/whatever")
    assert "/status" in say(env, "status")


def test_usage_reads_claude_only_for_a_project_that_runs_it(env, monkeypatch):
    e, reads = env[0], []
    text = "subscription\nCurrent session: 63% used · resets Dec 8, 3:10pm (Europe/Madrid)"
    fetch = lambda *a, **k: reads.append(1) or usage.parse(text)  # noqa: E731
    monkeypatch.setattr(usage, "fetch", fetch)
    monkeypatch.setattr(budget.SubscriptionBudget.__init__, "__defaults__", (fetch, 60, None, None))
    e.cfg.tool = "codex"
    e.set_budget(budget.make(e.cfg, e.store))
    assert say(env, "/usage") == "no Claude runs: per-tool caps only" and reads == []
    e.cfg.tool = "claude"
    e.set_budget(budget.make(e.cfg, e.store))
    assert "Current session: 63% used" in say(env, "/usage") and reads


def test_unknown_ticket_and_error(env):
    assert say(env, "/show T-99") == "no such ticket: T-099"
    env[0].board.create("a")
    env[0].cfg.billing.mode = "api"  # budget lacks nothing here: gate() exists on FixedBudget
    assert say(env, "/usage") == "test"


def test_unknown_chat_ignored(env):
    e, tr, _ = env
    tr.updates = [msg(1, "/stop secret", chat=7)]
    e.bot.poll()
    assert tr.sent() == []
    ev = e.store.events(5)[0]
    assert ev["kind"] == "telegram_ignored" and "secret" not in ev["message"] and "7" in ev["message"]


def test_offset_persists(env):
    e, tr, clock = env
    tr.updates = [msg(5, "/help")]
    e.bot.poll()
    assert e.store.get("telegram_offset") == "6"
    TelegramBot(e, [CHAT], tr, clock=lambda: NOW).poll()
    getups = [p for m, p in tr.calls if m == "getUpdates"]
    assert "offset" not in getups[0] and getups[1]["offset"] == 6


def test_transport_error_backoff_and_tick(env):
    e, tr, clock = env
    tr.error = urllib.error.HTTPError("https://api.telegram.org/botSECRET/x", 409, "bad", {}, None)
    e.tick()  # must not raise
    ev = e.store.events(5)
    assert any(x["kind"] == "telegram_error" and x["message"] == "HTTPError 409" for x in ev)
    assert all("SECRET" not in x["message"] for x in ev)
    n = len(tr.calls)
    clock[0] += 30
    e.bot.poll()
    assert len(tr.calls) == n
    clock[0] += 31
    tr.error = None
    e.bot.poll()
    assert len(tr.calls) == n + 1


def test_truncate_and_old_messages(env):
    e, tr, clock = env
    e.board.create("y" * 5000)
    assert len(say(env, "/status")) <= 4000
    tr.calls.clear()
    tr.updates = [msg(2, "/stop", date=NOW - 601)]
    e.bot.poll()
    assert e.store.get("paused") is None and tr.sent() == []


def test_tick_survives_bot_crash(env):
    e, _, _ = env

    class Boom:
        def poll(self):
            raise ValueError("token123")

    e.bot = Boom()
    e.tick()
    assert [ev["message"] for ev in e.store.events(10) if ev["kind"] == "telegram_error"] == ["ValueError"]


def test_release_command(env):
    e, tr, clock = env
    assert e.bot.handle("/release banana").startswith("release failed:")
    assert "/release" in e.bot.handle("/help")


def test_status_slowing_down_counts_running_agents(env):
    """T-298: /status says "Slowing down" when more agents run than the gate now allows."""
    from koi.budget import Gate
    e, _, _ = env
    e.cfg.billing.max_parallel = 3
    e.budget.gate = lambda fresh=False: Gate(1, "slow", kind="session_pace", message="Slowed to 1 of 3 agents: x",
                                             numbers="session 52% used, 41% of the window passed")
    e.running_total = lambda: 2
    out = say(env, "/status")
    assert "2 of 3 agents: session usage ahead of pace. Full speed when it catches up." in out  # T-377
