"""T-516: an outage of the AI service holds the tool for a while; no ticket fails, escalates or is planned again."""

import datetime as dt
import json

import pytest
from conftest import settle
from engine_helpers import _planned, happy_agent, make_engine, run_until_quiet
from test_conflicts import _replace, _roles, _scenario, resolving_agent

from koi import ops, outage, queue, runner_health
from koi.executors import Usage, parse_stream_json
from koi.store import Store
from koi.views import queue as queue_view
from koi.views import why

NOW = dt.datetime(2026, 1, 5, 12, 0, tzinfo=dt.timezone.utc)
TEXT = 'API Error: 529 {"type":"error","error":{"type":"overloaded_error","message":"Overloaded"}}'


def _end(spec, text=TEXT, status=529, **extra):
    """What `claude -p` leaves when its request fails: an error result, exit code 1, no result.json."""
    out = spec.workdir / "out"
    (out / "exit_code").write_text("1")
    (out / "stream.jsonl").write_text(json.dumps({
        "type": "result", "subtype": "success", "is_error": True, "result": text, "num_turns": 1,
        "api_error_status": status, "usage": {}, **extra}) + "\n")


def _down(role, spec):
    _end(spec)


def _over(e, tool="claude"):
    """The wait is over: move the stored time to the past."""
    state = json.loads(e.store.get(f"outage:{tool}"))
    past = dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=1)
    e.store.set(f"outage:{tool}", json.dumps({**state, "until": past.isoformat()}))


def _wait_minutes(e, tool="claude"):
    until = dt.datetime.fromisoformat(json.loads(e.store.get(f"outage:{tool}"))["until"])
    return round((until - dt.datetime.now(dt.timezone.utc)).total_seconds() / 60)


def _notices(e):
    return [m for m in (x["message"] for x in e.store.events(200) if x["kind"] == "notice") if "AI service" in m]


# ---------------------------------------------------------------- telling an outage
@pytest.mark.parametrize("stats, result, expected", [
    (Usage(api_status=529, text="x"), {}, True),
    (Usage(api_status=503, text="x"), {"status": "failed"}, True),
    (Usage(text="Repeated 529 Overloaded errors"), {}, True),
    (Usage(text="unexpected status 503 Service Unavailable"), {}, True),
    (Usage(text="API Error: Connection error."), {}, True),
    (Usage(text="API Error: Unable to connect to API (ECONNREFUSED)"), {}, True),
    (Usage(text="Unable to connect to API: SSL certificate has expired"), {}, False),  # does not pass by itself
    (Usage(api_status=400, text="the word overloaded in a bad request"), {}, False),
    (Usage(api_status=401, text="authentication_error"), {}, False),
    (Usage(text=""), {}, False),
    (Usage(api_status=529, text="x"), {"status": "success"}, False),
    (Usage(api_status=529, text="x"), {"status": "needs_human"}, False),
    (Usage(is_error=False, text="the service was overloaded"), {}, False),
    (Usage(subtype="error_max_turns", text="overloaded"), {}, False),
])
def test_what_counts_as_an_outage(stats, result, expected):
    assert outage.found(stats, result) is expected


def test_the_status_is_read_from_the_result_event(tmp_path):
    f = tmp_path / "stream.jsonl"
    for value, status in ((529, 529), (None, None), ("529", None)):
        f.write_text(json.dumps({"type": "result", "is_error": True, "api_error_status": value}) + "\n")
        assert parse_stream_json(f).api_status == status
    f.write_text(json.dumps({"type": "result", "is_error": True, "api_error_status": 429}) + "\n")
    assert parse_stream_json(f).limit_hit


def test_the_wait_grows_to_fifteen_minutes_and_starts_over(tmp_path):
    store, waits, now = Store(tmp_path / "koi.db"), [], NOW
    for run in range(1, 8):
        until, first = outage.note(store, "claude", run, run, now)
        waits.append(int((until - now).total_seconds() // 60))
        assert first is (run == 1) and outage.held_until(store, "claude", now) == until
        assert outage.held_until(store, "claude", until) is None and outage.held_until(store, "codex", now) is None
        now = until
    assert waits == [*runner_health.BACKOFF_MINUTES, 15, 15]
    assert outage.clear(store, "claude") and not outage.clear(store, "claude")
    assert outage.note(store, "claude", 9, 9, now) == (now + dt.timedelta(minutes=1), True)


def test_runs_that_were_going_together_are_one_failure(tmp_path):
    store = Store(tmp_path / "koi.db")
    until, _ = outage.note(store, "claude", 1, 3, NOW)
    assert outage.note(store, "claude", 2, 3, NOW + dt.timedelta(seconds=5)) == (until, False)
    late = NOW + dt.timedelta(minutes=5)  # after the wait: again the first delay, not a longer one
    assert outage.note(store, "claude", 3, 4, late) == (late + dt.timedelta(minutes=1), False)
    assert outage.note(store, "claude", 4, 4, late)[0] == late + dt.timedelta(minutes=1)  # run 4 was going too
    after = late + dt.timedelta(minutes=2)
    assert outage.note(store, "claude", 5, 5, after)[0] == after + dt.timedelta(minutes=2)


def test_a_damaged_state_holds_nothing(tmp_path):
    store = Store(tmp_path / "koi.db")
    for bad in ("{", "[]", '{"until": 5}', '{"until": "soon"}'):
        store.set("outage:claude", bad)
        assert outage.held_until(store, "claude", NOW) is None


# ---------------------------------------------------------------- the engine
def test_an_outage_leaves_the_ticket_as_it_was_and_the_work_goes_on_after_it(cfg):
    e = make_engine(cfg, _down)
    t = _planned(e)
    for _ in range(6):
        e.tick()
    runs = e.store.runs(t.id)
    assert [(r["role"], r["status"], r["outcome"]) for r in runs] == [("programmer", "interrupted", "outage")]
    now = e.board.get(t.id)
    assert now.status == "in_progress" and not now.meta.get("attempts") and not now.meta.get("replans")
    e.runner.script = happy_agent
    _over(e)
    run_until_quiet(e)
    assert e.board.get(t.id).status in ("done", "ready_to_merge")
    first, second = sorted((r for r in e.store.runs(t.id) if r["role"] == "programmer"), key=lambda r: r["id"])
    assert first["model"] == second["model"] and second["outcome"] == "success"
    assert not e.store.get("outage:claude")
    assert len(_notices(e)) == 1


def test_each_outage_in_a_row_waits_longer_and_is_told_once(cfg):
    e = make_engine(cfg, _down)
    _planned(e)
    waits = []
    for _ in range(6):
        e.tick()
        e.tick()
        waits.append(_wait_minutes(e))
        _over(e)
    assert waits == [1, 2, 4, 8, 15, 15]
    assert len(_notices(e)) == 1 and "529" in _notices(e)[0]


def test_a_learned_or_tried_model_is_kept_after_an_outage(cfg, cost_bias):
    e = make_engine(cfg, _down)
    t = _planned(e)
    e.tick()
    e.tick()
    e.store.db.execute("UPDATE runs SET model = 'haiku', model_reason = 'explore: haiku'")
    _over(e)
    model, reason = e.choose_model(e.board.get(t.id), "programmer")
    assert model == "haiku" and "an outage of the AI service does not change the model" in reason


def test_queue_and_why_name_the_wait_and_its_end(cfg, monkeypatch):
    monkeypatch.setattr("koi.textfmt.width", lambda: 100)
    e = make_engine(cfg, _down)
    t = _planned(e)
    e.tick()
    e.tick()
    snap = queue.load(e.store)
    place, entry = queue.entry(snap, t.id)
    until = dt.datetime.fromisoformat(json.loads(e.store.get("outage:claude"))["until"]).strftime("%H:%M")
    assert place == "waiting" and [r["code"] for r in entry["reasons"]] == ["ai_outage"] and not snap["unexplained"]
    header = queue_view.render_text(snap).splitlines()[0]
    assert "AI service" in header and "until " in header and until in header
    text = " ".join(why.ticket(cfg, e.board, e.store, t.id, alive=True).split("Decisions")[0].split())
    assert "AI service of Claude does not answer" in text and until in text


def test_a_stage_on_another_tool_and_a_command_stage_go_on(cfg, monkeypatch):
    e = make_engine(cfg, happy_agent)
    t = _planned(e)
    outage.note(e.store, "claude", 0, 0, dt.datetime.now(dt.timezone.utc))
    assert e.candidates() == []
    monkeypatch.setattr(e, "_tool", lambda stage: "codex")
    assert [(x.id, role) for x, role in e.candidates()] == [(t.id, "programmer")]
    monkeypatch.undo()
    monkeypatch.setattr(e, "role_for", lambda ticket: "command")
    assert [(x.id, role) for x, role in e.candidates()] == [(t.id, "command")]


def test_a_fallback_tool_waits_out_its_own_outage_only(cfg, monkeypatch):
    e = make_engine(cfg, happy_agent)
    t = _planned(e)
    now = dt.datetime.now(dt.timezone.utc)
    monkeypatch.setattr(e, "fallback_tool", lambda ticket, role: "codex")
    e.store.set("paused_until", (now + dt.timedelta(hours=1)).isoformat())
    outage.note(e.store, "claude", 0, 0, now)  # Claude is paused anyway
    assert [x.id for x, _ in e.candidates()] == [t.id]
    outage.note(e.store, "codex", 0, 0, now)
    assert e.candidates() == [] and e.start_fallbacks([(t, "programmer")], 1) == 0
    assert e.runner.started == []


def test_ordinary_failures_limits_and_logins_are_no_outage(cfg):
    def ends(**kw):
        e = make_engine(cfg, lambda role, spec: _end(spec, **kw))
        t = _planned(e)
        e.tick()
        e.check_runs()
        run, ticket = e.store.runs(t.id)[0], e.board.get(t.id)
        assert not e.store.get("outage:claude")
        for key in ("paused", "paused_until"):
            e.store.set(key, None)
        e.board.update(t.id, status="done")
        return run["outcome"], int(ticket.meta.get("attempts") or 0)

    assert ends(text="I could not do it", status=None) == ("no_result", 1)
    assert ends(text="API Error: 400 invalid_request_error", status=400) == ("no_result", 1)
    assert ends(text="You've hit your session limit", status=429) == ("limit", 0)
    assert ends(text="Not logged in · Please run /login", status=None) == ("no_credential", 0)


def test_resume_force_ends_the_wait(cfg):
    e = make_engine(cfg, happy_agent)
    outage.note(e.store, "claude", 0, 0, dt.datetime.now(dt.timezone.utc))
    ops.resume(e.store, e.board)
    assert e.store.get("outage:claude")
    ops.resume(e.store, e.board, force=True)
    assert not e.store.get("outage:claude")


# ---------------------------------------------------------------- the conflict resolver
def test_a_resolver_run_hit_by_an_outage_uses_no_try(cfg, tmp_path):
    agent = resolving_agent()
    e, t, _ = _scenario(cfg, tmp_path, agent, {"app.py": _replace(1, "base\n")}, {"app.py": _replace(1, "feature\n")})
    e.runner.script = _down
    e.merge(t)
    settle(e)
    e.check_runs()
    assert [(r["role"], r["status"], r["outcome"]) for r in e.store.runs(t.id)] == [("resolver", "interrupted", "outage")]
    assert json.loads(e.store.get(f"resolver:{t.id}"))["tries"] == 0 and e._resolver_runs(t.id)["runs"] == 0
    for _ in range(3):
        e.tick()
        settle(e)
    assert _roles(e) == ["resolver"] and "does not answer" in e._parked_merge[t.id]["why"]
    assert not e.store.get("resolver_reserved")  # the slot is free for other tools and command stages
    e.runner.script = agent
    _over(e)
    run_until_quiet(e, 6)
    assert e.board.get(t.id).status == "done"
    assert [r["model"] for r in e.store.runs(t.id) if r["role"] == "resolver"] == ["haiku", "haiku"]
