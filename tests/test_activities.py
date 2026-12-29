"""One list of what runs now, AI agents and work without AI, for the queue, the cards and koi status (T-441)."""

import datetime as dt
import json
import threading

import pytest

from koi import activities, deploys, queue, workflow as w
from koi.commands import tickets
from koi.views import status as status_view
from koi.web import api_board

from engine_helpers import FixedBudget, happy_agent, make_engine


@pytest.fixture
def engine(cfg):
    """An engine whose agents never finish on their own, plus `block(key, ticket)`: a background job that runs."""
    e = make_engine(cfg, happy_agent, FixedBudget(3))
    gate = threading.Event()
    e.block = lambda key, tid=None: e.background.submit(key, lambda: gate.wait(30), ticket_id=tid)
    yield e
    gate.set()


def _snap(e):
    e.save_queue_snapshot()
    return queue.load(e.store)


def _run(e, tid, role, model="sonnet"):
    return e.store.add_run(tid, role, model)


def test_agents_and_command_work_share_one_list_and_are_counted_apart(engine):
    e = engine
    a, b = (e.board.create(n, status="review", role="reviewer") for n in "AB")
    _run(e, a.id, "reviewer")
    e.block(f"merge:{b.id}", b.id)
    snap = _snap(e)
    assert [(r["id"], r["role"], r["ai"]) for r in snap["running"]] == [(a.id, "reviewer", True), (b.id, "merge", False)]
    assert snap["running"][1]["since"]  # koi knows when the tests started
    assert snap["now"]["agents_used"] == 1 and snap["now"]["work"] == {"merge": 1}
    text = queue.render_text(snap)
    assert text.splitlines()[0].startswith(f"agents #- 1/{snap['now']['agents_max']}  1 merge")
    assert any(ln.split()[:4] == [b.id, "merge", "no", "AI"] for ln in text.splitlines())
    assert "ID" in text and "ROLE" in text
    assert tickets._queue_notes(snap)[b.id] == "running: merge (no AI)"
    assert "> merge tests" in status_view.work(e.store, e.board, [], True)
    assert snap["running"][1]["label"] == "merge tests · no AI" and snap["running"][0]["label"] is None


def test_a_command_stage_of_any_name_is_its_own_kind(engine):
    e = engine
    e.cfg.workflow = w.Workflow([
        w.Stage("backlog", roles=["planner"], on_pass="smoke_test"),
        w.Stage("smoke_test", tool="command", command="true", on_pass="done", on_fail="backlog"),
        w.Stage("done", kind="automatic", on_pass="done")])
    e.board.statuses = e.board.for_config(e.cfg).statuses
    t = e.board.create("A")
    e.board.update(t.id, status="smoke_test")
    _run(e, t.id, "command", None)
    snap = _snap(e)
    assert snap["now"]["agents_used"] == 0 and snap["now"]["work"] == {"smoke_test": 1}
    assert activities.badges(snap["running"])[t.id]["label"] == "command stage: smoke test · no AI"
    note = status_view.work(e.store, e.board, [], True)
    assert "> command stage: smoke test, no AI, " in note and "running command" not in note


def test_every_background_job_is_listed_even_an_unknown_one(engine):
    e = engine
    e.background.max_workers = 9
    ids = [e.board.create(n, status="in_progress", role="programmer").id for n in "ABC"]
    e.block(f"refresh:{ids[0]}", ids[0])
    e.block(f"brand_new:{ids[1]}", ids[1])
    e.block(f"rules:{ids[2]}", ids[2])
    e.block("mcp:figma", ids[2])  # a server check is no work on the ticket
    kinds = {(r["ticket_id"], r["role"], r["doing"]) for r in e.activities()}
    assert kinds == {(ids[0], "refresh", "refreshing branch"), (ids[1], "brand_new", "brand new"),
                     (ids[2], "merge", "resolving conflicts (rules)"), (None, "mcp check", "mcp check")}


def test_a_job_that_waits_for_a_worker_does_not_run(engine):
    e = engine
    e.background.max_workers = 1
    a, b = (e.board.create(n, status="testing", role="tester").id for n in "AB")
    e.block(f"check:{a}", a)
    e.block(f"check:{b}", b)
    assert [r["ticket_id"] for r in e.activities()] == [a]


def test_tickets_that_ship_together_are_one_merge(engine):
    e = engine
    a, b = (e.board.create(n, status="ready_to_merge").id for n in "AB")
    e._merges[a] = {"kind": "merge", "ticket": a, "members": [a, b], "ws": e.cfg.runs_dir / "merge-x"}
    e.block(f"merge:{a}", a)
    rows = e.activities()
    assert {r["doing"] for r in rows} == {"merge tests"}
    assert [r["ticket_id"] for r in rows] == [a, b] and activities.work(rows) == {"merge": 1}


def test_a_running_deploy_belongs_to_no_ticket(engine):
    e = engine
    deploys.set_known(e.store, ["dev", "prod"])
    deploys.save(e.store, "dev", {"state": "running", "started": "2026-12-23T10:00:00+00:00"})
    deploys.save(e.store, "prod", {"state": "ok"})
    snap = _snap(e)
    assert [(r["id"], r["ticket"], r["role"]) for r in snap["running"]] == [("deploy-dev", None, "deploy")]
    assert tickets._queue_notes(snap) == {} and activities.badges(snap["running"]) == {}
    assert "deploy-dev" in queue.render_text(snap)


def test_a_blocking_step_shows_at_once_and_leaves_again(engine):
    e = engine
    t = e.board.create("A", status="ready_to_merge")
    before = _snap(e)
    assert any(x["id"] == t.id for g in before["waiting"] for x in g["entries"])
    with e.showing("merge", [t.id]):
        snap = queue.load(e.store)
        assert [r["doing"] for r in snap["running"]] == ["merging"] and snap["now"]["work"] == {"merge": 1}
        assert not any(x["id"] == t.id for g in snap["waiting"] for x in g["entries"])
    with e.showing("job", name="image_rebuild"):
        assert queue.load(e.store)["running"][0]["id"] == "image_rebuild"
    assert queue.load(e.store)["running"] == []


def test_only_the_process_that_runs_the_loop_changes_the_saved_queue(engine):
    e = engine
    saved = {"now": {}, "running": [{"id": "T-9", "role": "merge", "model": "no AI"}]}
    e.store.set("queue", json.dumps(saved))  # written by the supervisor; `e` is a CLI command
    with e.showing("merge", ["T-1"]):
        assert queue.load(e.store) == saved
    e.stop_background()
    assert queue.load(e.store) == saved


def test_stopping_koi_clears_the_command_work(cfg):
    e = make_engine(cfg, happy_agent, FixedBudget(1))
    t = e.board.create("A", status="ready_to_merge")
    stopped = threading.Event()
    e.runner.stop_command = lambda name: stopped.set()
    e.background.submit(f"merge:{t.id}", lambda: stopped.wait(30), ticket_id=t.id)
    assert _snap(e)["running"]
    e.stop_background()
    assert queue.load(e.store)["running"] == []


def test_the_count_stands_before_the_limit_and_plurals():
    snap = {"now": {"agents_used": 2, "agents_max": 2, "work": {"check": 1, "merge": 2},
                    "limit": {"text": "2 of 2 agents: all slots are busy."}}}
    assert queue.render_text(snap).splitlines()[0] == "agents ## 2/2  1 check, 2 merges  2 of 2 agents: all slots are busy."
    snap["now"]["limit"] = {"text": "Paused: week usage over 90%."}
    assert queue.render_text(snap).splitlines()[0] == "agents ## 2/2  1 check, 2 merges  Paused: week usage over 90%."
    assert activities.work_text({"refresh": 2, "smoke_test": 1}) == "2 refreshes, 1 smoke test"
    assert activities.work_text(None) == ""


def test_a_snapshot_of_an_older_koi_still_reads():
    old = [{"id": "T-1", "role": "merge", "model": "no AI"}, {"id": "T-2", "role": "tester", "model": "opus"}]
    assert activities.badges(old) == {"T-1": {"kind": "merge", "label": "merging · no AI", "since": None}}
    assert activities.badges(None) == {}
    assert tickets._queue_notes({"running": old}) == {"T-1": "running: merge (no AI)", "T-2": "running: tester (opus)"}


@pytest.mark.parametrize("alive", [True, False])
def test_cards_get_the_badge_only_while_koi_runs(engine, monkeypatch, alive):
    e = engine
    t = e.board.create("A", status="ready_to_merge")
    e.block(f"merge:{t.id}", t.id)
    _snap(e)
    monkeypatch.setattr(api_board.common, "load_project", lambda name: e.cfg)
    monkeypatch.setattr(api_board, "read_state", lambda: {"supervisor": {"running": alive}})
    row = next(r for r in api_board.project_detail(e.cfg.name)["tickets"] if r["id"] == t.id)
    assert (row["work"] or {}).get("label") == ("merge tests · no AI" if alive else None)
    assert row["run"] is None and row["wait"] is None
    monkeypatch.setattr(api_board, "_part", lambda warnings, what, fn, empty: empty)
    assert api_board.ticket_detail(e.cfg.name, t.id)["work"] == row["work"]  # the ticket view says the same


def test_a_card_that_waits_says_for_what(engine, monkeypatch):
    e = engine
    ids = [e.board.create(n, status=s).id for n, s in (("A", "planned"), ("B", "planned"), ("C", "needs_human"))]
    e.store.set("queue", json.dumps({"next": [{"id": ids[0]}], "waiting": [
        {"code": "usage_slow", "entries": [{"id": ids[1], "reasons": [{"code": "usage_slow", "text": "Session pacing"}]}]},
        {"code": "status:needs_human", "entries": [{"id": ids[2]}]}]}))
    monkeypatch.setattr(api_board.common, "load_project", lambda name: e.cfg)

    def waits(alive):
        monkeypatch.setattr(api_board, "read_state", lambda: {"supervisor": {"running": alive}})
        return {r["id"]: r["wait"] for r in api_board.project_detail(e.cfg.name)["tickets"]}

    assert waits(True) == {ids[0]: {"label": "waiting for a free slot", "why": ""},
                           ids[1]: {"label": "waiting · paced", "why": "Session pacing"}, ids[2]: None}
    assert set(waits(False).values()) == {None}
    _run(e, ids[1], "programmer")  # started since the snapshot was written
    assert waits(True)[ids[1]] is None


def test_the_terminal_label_has_the_time_and_plain_ascii():
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=4, seconds=5)).isoformat()
    row = activities.row("merge:T-1", "merge", "T-1", since=since)
    assert activities.label_for(row) == "merge tests · no AI · 4 min"
    assert activities.label_for(row, unicode=False) == "merge tests, no AI, 4 min"
    assert activities.label_for({**row, "since": None}) == "merge tests · no AI"


def test_a_command_run_has_no_role_and_model_tag():
    assert api_board.role_tag(None, {"role": "command", "model": None}) is None
