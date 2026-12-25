"""T-365: a pause says what paused koi, the numbers and when it ends, on every surface, also after a restart."""
import datetime as dt
import json

from engine_helpers import FixedBudget, happy_agent, make_engine
from koi import ops, pause, queue, times
from koi.budget import Gate
from koi.store import Store
from koi.web import api_board, common

NUMBERS = "week 79% used, 69% of the week passed, 10 ahead"


class WeekPaced(FixedBudget):
    def __init__(self, resume):
        super().__init__(0, resume)

    def gate(self, fresh=False):
        return Gate(0, "week pace", self.resume_at, kind="week_pace", message="Paused", numbers=NUMBERS,
                    cause="week_pace")


def _paused_engine(cfg):
    resume = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=2)
    e = make_engine(cfg, happy_agent, WeekPaced(resume))
    for n in ("One", "Two"):
        e.board.create(n)
    e.tick()
    return e, resume


def _check(e):
    assert not [dict(x) for x in e.store.events_of_kind("queue_error")], [dict(x) for x in e.store.events_of_kind("queue_error")]
    st = ops.status_text(e.cfg, e.store, e.board, True)
    q = queue.render_text(queue.load(e.store))
    api = queue.load(e.store)["now"]["limit"]["text"]
    for text in (st, api):
        assert "Paused: week usage ahead of pace. Resuming " in text and "session" not in text
        assert "No ready work" not in text
    # the CLI queue says the cause and the end time only (T-383); `koi usage` has the numbers
    assert q.splitlines()[0].startswith("agents -- 0/") and "  paused: week pace, until " in q.splitlines()[0]
    assert "No ready work" not in q
    assert "waiting for tokens" not in q.lower()


def test_week_pacing_pause_says_so_everywhere_and_after_restart(cfg):
    e, resume = _paused_engine(cfg)
    assert json.loads(e.store.get("pause_info"))["cause"] == "week_pace"
    _check(e)
    e2 = make_engine(cfg, happy_agent, WeekPaced(resume))  # restart: new engine, same store
    e2.tick()
    _check(e2)
    p = pause.pause_state(Store(cfg.db_path))
    assert p["by"] == "week_pace" and p["numbers"] == NUMBERS


def test_speed_headline_paused_never_no_ready_work(cfg):
    e, _ = _paused_engine(cfg)
    p = pause.pause_state(e.store)
    info = ops.speed_info(None, running=0, mx=2, pause=p, ready=6)
    assert info["paused"] and info["cause"] == "week_pace" and info["text"].startswith("Paused: week usage ahead of pace. Resuming ")
    assert "No ready work" not in info["text"] and info["resume_at"] == p["until"]


def test_manual_pause_says_paused_by_you(cfg):
    e = make_engine(cfg, happy_agent)
    e.board.create("One")
    e.store.set("paused", "1")
    e.tick()
    assert "Paused by you" in ops.status_text(cfg, e.store, e.board, True)
    assert "paused: by you" in queue.render_text(queue.load(e.store)).splitlines()[0]
    assert ops.speed_info(None, 0, 2, pause=pause.pause_state(e.store))["text"].startswith("Paused by you")


def test_empty_queue_is_no_ready_work_and_ready_tickets_are_held_back():
    assert ops.speed_info(None, running=0, mx=2, ready=0)["text"].startswith("0 of 2 agents: no ready work")
    held = ops.speed_info(None, running=0, mx=2, ready=3)
    assert held["cause"] == "held" and held["text"].startswith("0 of 2 agents: 3 ready tickets wait")


def test_old_pause_without_info_says_paused_for_usage(cfg):
    store = Store(cfg.db_path)
    store.set("paused_until", (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1)).isoformat())
    p = pause.pause_state(store)
    assert pause.pause_text(p).startswith("Paused for usage. Resuming ")
    assert pause.pause_state(Store(cfg.db_path), now=dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=2)) is None


def test_earliest_needs_every_project_paused():
    a = {"by": "week_pace", "until": "2026-12-20T10:00:00+00:00", "numbers": "", "cause": "week_pace"}
    b = {**a, "until": "2026-12-20T09:00:00+00:00"}
    assert pause.earliest([a, b]) is b and pause.earliest([a, None]) is None


def test_resume_force_clears_pause_info(cfg):
    e, _ = _paused_engine(cfg)
    ops.resume(e.store, e.board, force=True)
    assert e.store.get("pause_info") is None and pause.pause_state(e.store) is None


def test_overview_pause_fallback_for_old_state_json():
    later = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1)).isoformat()
    sp = pause.overview_pause({}, [{"paused_until": later}, {"paused_until": later}])
    assert sp["by"] == "usage_pause" and "Paused for usage" in ops.speed_info(None, 0, 2, pause=sp)["text"]
    assert pause.overview_pause({}, [{"paused_until": later}, {"paused_until": None}]) is None
    given = {"by": "week_pace", "until": later, "numbers": "n", "cause": "week_pace"}
    assert pause.overview_pause({"pause": given}, []) is given


def test_cli_api_overview_and_queue_give_the_same_headline(cfg):
    e, _ = _paused_engine(cfg)
    queued = queue.load(e.store)["now"]["limit"]["text"]
    p = pause.pause_state(e.store)
    common.state_path().parent.mkdir(parents=True, exist_ok=True)
    common.state_path().write_text(json.dumps({
        "supervisor": {"running": True, "updated": dt.datetime.now(dt.timezone.utc).isoformat()},
        "projects": {}, "speed": {"running": 0, "max": 2, "pause": p}}))
    api = api_board.overview()["speed"]["text"]
    cli = ops.speed_info(None, running=0, mx=2, pause=p)["text"]
    assert api == queued and times.localize(api) == cli  # the API keeps the UTC time token
    assert cli.startswith("Paused: week usage ahead of pace. Resuming ")
    assert queue.render_text(queue.load(e.store)).splitlines()[0].endswith(f"paused: week pace, until {cli.split('Resuming ')[1][:-1]}")


def test_status_text_says_the_pause_once(cfg):
    e, _ = _paused_engine(cfg)
    assert ops.status_text(cfg, e.store, e.board, True).count("week usage ahead of pace") == 1
    assert ops.status_text(cfg, e.store, e.board, False).count("week usage ahead of pace") == 1  # stopped: header only
