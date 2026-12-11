import datetime as dt

from koi.board import Board
from koi.telegram import TelegramBot

from test_engine import make_engine

UTC = dt.timezone.utc



def make(cfg):
    e = make_engine(cfg, lambda *a, **k: None)
    sent = []
    e.notify = lambda text, **k: sent.append((k.get("kind"), text))
    return e, sent


def kinds(sent):
    return [k for k, _ in sent]


def test_pause_sends_one_digest_then_again_after_resume(cfg):
    e, sent = make(cfg)
    soon = dt.datetime.now(UTC) + dt.timedelta(hours=1)
    e._pause_for("usage", soon)
    e._pause_for("usage", soon)  # next tick, still paused
    assert kinds(sent).count("digest") == 1
    assert e.store.get("digest_last")
    e.store.set("paused_until", None)
    e._pause_for("usage", soon)
    assert kinds(sent).count("digest") == 2


def test_digest_failure_never_stops_pause(cfg, monkeypatch):
    e, sent = make(cfg)
    monkeypatch.setattr(e, "build_digest", lambda now=None: 1 / 0)
    e._pause_for("usage", None)
    assert "pause" in kinds(sent) and "digest" not in kinds(sent)


def at(hour):
    local = dt.datetime.now().astimezone().replace(hour=hour, minute=0, second=0, microsecond=0)
    return local.astimezone(UTC)


def test_daily_digest_rules(cfg):
    e, sent = make(cfg)
    e.maybe_daily_digest(at(9))
    assert sent == []  # nothing happened
    Board(cfg.dir / "board").create("x", status="needs_human")
    e.maybe_daily_digest(at(7))
    assert sent == []  # too early
    e.maybe_daily_digest(at(9))
    assert kinds(sent) == ["digest"]
    e.maybe_daily_digest(at(9) + dt.timedelta(hours=5))
    assert kinds(sent) == ["digest"]  # < 20 h
    e.maybe_daily_digest(at(9) + dt.timedelta(hours=24))
    assert kinds(sent) == ["digest", "digest"]


def test_telegram_digest_command_does_not_mark(cfg):
    e, _ = make(cfg)
    bot = TelegramBot(e, [1], None)
    out = bot.handle("/digest")
    assert out.startswith("koi digest") and e.store.get("digest_last") is None
    assert "/digest" in bot.handle("/help")


def test_dashboard_digest_only_while_paused(cfg):
    from koi.store import Store
    from koi.web import server
    store = Store(cfg.db_path)
    board = Board(cfg.dir / "board")
    assert server._paused_digest(cfg, store, board) is None
    store.set("paused", "1")
    assert server._paused_digest(cfg, store, board)["project"] == cfg.name
    store.set("paused", None)
    store.set("paused_until", (dt.datetime.now(UTC) + dt.timedelta(hours=1)).isoformat())
    assert server._paused_digest(cfg, store, board) is not None
    store.set("paused_until", (dt.datetime.now(UTC) - dt.timedelta(hours=1)).isoformat())
    assert server._paused_digest(cfg, store, board) is None
