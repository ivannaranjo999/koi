"""Operator commands in koi.ops: plain strings, no printing."""

import pytest

from koi.views import cost as cost_view
from koi import ops
from koi.board import Board
from koi.store import Store


@pytest.fixture
def env(cfg):
    return cfg, Store(cfg.db_path), Board(cfg.board_dir)


def test_status_hides_done_unless_all(env):
    cfg, store, board = env
    board.create("Open one")
    d = board.create("Finished one", status="done")
    text = ops.status_text(cfg, store, board, running=True)
    assert "Open one" in text and "Finished one" not in text
    assert "running" in text.splitlines()[0]
    assert d.id in ops.status_text(cfg, store, board, running=False, all_tickets=True)
    assert "stopped" in ops.status_text(cfg, store, board, running=False).splitlines()[0]


def test_status_empty_board(env):
    cfg, store, board = env
    assert "no open tickets" in ops.status_text(cfg, store, board, True)


def test_create_goal(env):
    _, _, board = env
    msg = ops.create_goal(board, " Add thing ", details="more", priority=2)
    t = board.tickets()[0]
    assert msg == f"{t.id} created; the planner picks it up next"
    assert t.status == "backlog" and t.meta["priority"] == 2
    assert "## Details\nmore" in t.path.read_text()


def test_retry_resets_and_picks_target(env):
    _, _, board = env
    t = board.create("x", status="needs_human")
    board.update(t.id, attempts=3, bounces=2, return_to="review")
    assert ops.retry(board, t.id, note="try again") == f"{t.id} moved to review"
    t = board.get(t.id)
    assert t.status == "review" and t.meta["attempts"] == 0 and t.meta["bounces"] == 0
    assert "human note: try again" in t.path.read_text()
    assert ops.retry(board, t.id, to="testing") == f"{t.id} moved to testing"
    board.update(t.id, status="needs_human", return_to="done", branch="koi/x")
    assert ops.retry(board, t.id).endswith("in_progress")
    board.update(t.id, status="needs_human", return_to=None, branch=None)
    assert ops.retry(board, t.id).endswith("planned")


def test_retry_resets_docs_bounces(env):
    _, _, board = env
    t = board.create("x", status="needs_human")
    board.update(t.id, bounces=3, docs_bounces=3, return_to="review")
    ops.retry(board, t.id)
    assert not board.get(t.id).meta.get("docs_bounces")


def test_pause_resume_global(env):
    _, store, board = env
    assert "paused" in ops.pause(store, board)
    assert store.get("paused") == "1"
    store.set("paused_until", "2030-01-01T00:00:00+00:00")
    ops.resume(store, board)
    assert store.get("paused") is None and store.get("paused_until")
    ops.resume(store, board, force=True)
    assert store.get("paused_until") is None


def test_pause_resume_ticket(env):
    _, store, board = env
    t = board.create("x", status="review")
    assert ops.pause(store, board, t.id) == f"{t.id} moved to paused"
    assert board.get(t.id).meta["return_to"] == "review"
    assert store.get("paused") is None
    assert ops.resume(store, board, t.id) == f"{t.id} resumed"
    assert board.get(t.id).status == "review"


def test_set_status_and_id_normalizing(env):
    _, _, board = env
    t = board.create("x")
    assert ops.set_status(board, "t-001", "done", "marked done") == f"{t.id} moved to done"
    assert board.get(t.id).status == "done"


def test_unknown_id_raises(env):
    cfg, store, board = env
    for call in (lambda: ops.show_text(cfg, board, store, "T-99"), lambda: ops.retry(board, "99"),
                 lambda: ops.set_status(board, "99", "done", "n"), lambda: ops.resume(store, board, "99")):
        with pytest.raises(KeyError):
            call()


def test_show_text(env):
    cfg, store, board = env
    t = board.create("Shown")
    rid = store.add_run(t.id, "planner", "m")
    store.update_run(rid, cost_usd=0.5)
    text = ops.show_text(cfg, board, store, t.id)
    assert "Shown" in text and "--- runs ---" in text and "$0.50" in text


def test_cost_text(env):
    cfg, store, board = env
    t = board.create("x", status="done")
    rid = store.add_run(t.id, "programmer", "m")
    store.update_run(rid, cost_usd=1.25)
    for period in ("today", "week", "month"):
        text = cost_view.render(cost_view.data(cfg, store, board, period))
        assert "$1.25" in text and "programmer" in text
    assert "$1.25 average over 1 done ticket(s)" in text
    with pytest.raises(ValueError):
        cost_view.data(cfg, store, board, "year")


def test_usage_text():
    class U:
        raw = "Session 10%\n\nWhat's contributing\nstuff"
        windows = []  # a real Usage has them; none here means no window lacks a reset

    assert ops.usage_text(U()) == "Session 10%"
    assert "stuff" in ops.usage_text(U(), full=True)
    assert "Could not read" in ops.usage_text(None)


def test_status_shows_complexity_and_risk(env):
    cfg, store, board = env
    board.create("Plain", complexity="small")
    board.create("Scary", complexity="medium", risk="sensitive")
    text = ops.status_text(cfg, store, board, running=True)
    assert "Plain (small)" in text and "Scary (medium, sensitive)" in text


def test_two_programmer_conflicts_do_not_double_count(env):
    _, store, _ = env

    def run(role, cost, at):
        rid = store.add_run("T-A", role, "m")
        store.update_run(rid, cost_usd=cost)
        store.db.execute("UPDATE runs SET started_at = ? WHERE id = ?", (at, rid))

    def ev(ts):
        store.event("conflict", "resolution=programmer files=a.py resolver_tries=0", "T-A")
        store.db.execute("UPDATE events SET ts = ? WHERE id = (SELECT MAX(id) FROM events)", (ts,))

    run("programmer", 1.0, "2026-01-01T00:00:00Z")
    ev("2026-01-01T00:01:00Z")
    run("reviewer", 0.5, "2026-01-01T00:02:00Z")
    ev("2026-01-01T00:03:00Z")
    run("programmer", 2.0, "2026-01-01T00:04:00Z")
    store.db.commit()
    assert [r["cost"] for r in store.resolutions()] == [pytest.approx(0.5), pytest.approx(2.0)]


def _run_ev(store):
    def run(role, cost, at):
        rid = store.add_run("T-A", role, "m")
        store.update_run(rid, cost_usd=cost)
        store.db.execute("UPDATE runs SET started_at = ? WHERE id = ?", (at, rid))

    def ev(msg, ts):
        store.event("conflict", msg, "T-A")
        store.db.execute("UPDATE events SET ts = ? WHERE id = (SELECT MAX(id) FROM events)", (ts,))
    return run, ev


def test_failed_resolver_cost_counted_once_across_programmer_conflicts(env):
    _, store, _ = env
    run, ev = _run_ev(store)
    run("resolver", 0.3, "2026-01-01T00:00:00Z")
    ev("resolution=resolver files=a.py failed: markers left", "2026-01-01T00:00:30Z")
    ev("resolution=programmer files=a.py resolver_tries=1", "2026-01-01T00:01:00Z")
    run("programmer", 1.0, "2026-01-01T00:02:00Z")
    ev("resolution=programmer files=a.py resolver_tries=0", "2026-01-01T00:03:00Z")
    run("programmer", 2.0, "2026-01-01T00:04:00Z")
    store.db.commit()
    costs = [r["cost"] for r in store.resolutions()]
    assert costs == [pytest.approx(1.3), pytest.approx(2.0)]
    assert sum(costs) == pytest.approx(3.3)


def test_two_resolver_resolutions_split_resolver_cost(env):
    _, store, _ = env
    run, ev = _run_ev(store)
    run("resolver", 0.1, "2026-01-01T00:00:00Z")
    ev("resolution=resolver files=a.py run=1", "2026-01-01T00:01:00Z")
    run("resolver", 0.2, "2026-01-01T00:02:00Z")
    ev("resolution=resolver files=b.py run=2", "2026-01-01T00:03:00Z")
    store.db.commit()
    assert [r["cost"] for r in store.resolutions()] == [pytest.approx(0.1), pytest.approx(0.2)]


def test_conflict_kinds_counted_with_cost_and_old_db_opens(env, tmp_path):
    import sqlite3

    cfg, store, board = env
    store.event("merge", "kind=none", "T-001")
    store.event("conflict", "resolution=auto files=CHANGELOG.md union", "T-002")
    rid = store.add_run("T-003", "resolver", "haiku")
    store.update_run(rid, cost_usd=0.10)
    store.event("conflict", "resolution=resolver files=a.py,b.py run=1 cost=$0.10", "T-003")
    store.event("conflict", "resolution=resolver files=a.py failed: markers left", "T-004")  # a failed try
    store.event("conflict", "resolution=programmer files=c.py resolver_tries=0", "T-005")
    rid = store.add_run("T-005", "programmer", "sonnet")  # after the handoff
    store.update_run(rid, cost_usd=0.50)
    tot = ops.conflict_totals(store)
    assert {k: v["count"] for k, v in tot.items()} == {"none": 1, "auto": 1, "resolver": 1, "programmer": 1}
    assert tot["resolver"]["cost"] == pytest.approx(0.10) and tot["programmer"]["cost"] == pytest.approx(0.50)
    assert tot["none"]["cost"] == 0 and tot["auto"]["cost"] == 0
    text = cost_view.render(cost_view.data(cfg, store, board, "month"))
    assert "MERGES, BY HOW CONFLICTS" in text and "resolver" in text and "$0.50" in text
    assert "resolver 1 ($0.10), programmer 1 ($0.50)" in cost_view.phone(cost_view.data(cfg, store, board, "month"))
    assert "resolved by resolver, $0.10 in a.py, b.py" in ops.resolution_text(store.resolutions(ticket_id="T-003")[0])
    board.create("x")
    status = ops.status_text(cfg, store, board, running=True)
    assert "merges: none 1, auto 1, resolver 1 ($0.10), programmer 1 ($0.50)" in status
    # a database from before this change (no new columns were needed) still opens
    old = tmp_path / "old.db"
    c = sqlite3.connect(old)
    c.executescript("CREATE TABLE events (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL,"
                    " ticket_id TEXT, kind TEXT NOT NULL, message TEXT NOT NULL);")
    c.commit()
    c.close()
    assert Store(old).resolutions() == []


def test_cost_text_without_merges_has_no_conflict_section(env):
    cfg, store, board = env
    assert "MERGES" not in cost_view.render(cost_view.data(cfg, store, board, "month"))


def test_create_goal_kind_bug_and_default_feature(env):
    _, _, board = env
    msg = ops.create_goal(board, "Crash on save", kind="bug")
    assert msg == "T-001 created as a bug; the planner picks it up next"
    ops.create_goal(board, "Nicer export")
    kinds = {t.title: t.kind for t in board.tickets()}
    assert kinds == {"Crash on save": "bug", "Nicer export": "feature"}


def test_set_kind_marks_bug_and_logs(env):
    _, _, board = env
    t = board.create("Login fails")
    assert ops.set_kind(board, t.id, "bug") == "T-001 marked as bug"
    got = board.get(t.id)
    assert got.kind == "bug" and "human: kind -> bug" in got.body


def test_status_shows_split_summary(env):
    cfg, store, board = env
    p = board.create("Big goal", status="split")
    board.create("Part one", status="done", parent=p.id)
    board.create("Part two", parent=p.id)
    text = ops.status_text(cfg, store, board, running=True)
    assert "split into " in text and ", 1 of 2 done" in text


def test_status_shows_usage_line_when_a_window_has_no_reset(env):
    from koi import usage as usage_mod

    cfg, store, board = env
    u = usage_mod.Usage(session=usage_mod.Window(40, None), subscription=True)
    lines = ops.status_text(cfg, store, board, True, usage=u).splitlines()
    assert "  usage: session 40% (reset time unknown)" in lines


def test_status_has_no_usage_line_when_every_reset_is_known(env):
    import datetime as dt

    from koi import usage as usage_mod

    cfg, store, board = env
    when = dt.datetime(2026, 12, 8, 15, 10, tzinfo=dt.timezone.utc)
    u = usage_mod.Usage(session=usage_mod.Window(40, when))
    assert "usage:" not in ops.status_text(cfg, store, board, True, usage=u)
    assert "usage:" not in ops.status_text(cfg, store, board, True)


def test_status_gate_line_right_after_header(env):
    cfg, store, board = env
    gi = {"kind": "slow_band", "allowed": 1, "max": 3, "message": "Slowed to 1 of 3 agents: usage high",
          "setting": "billing.slow_band", "resume_at": None}
    lines = ops.status_text(cfg, store, board, True, gate_info=gi).splitlines()
    assert lines[1].strip().startswith("Usage line: Slowed to 1 of 3 agents") and "billing.slow_band" in lines[1]
    full = ops.status_text(cfg, store, board, True, gate_info={**gi, "allowed": 3, "kind": "full"})
    assert "Usage line" not in full and "Usage line" not in ops.status_text(cfg, store, board, True)
    assert full.splitlines()[1].strip().startswith("No ready work: 0 of 3 agents")  # T-299: never silent


def test_status_text_show_speed_false_and_all_projects_line(cfg):
    store, board = Store(cfg.db_path), Board(cfg.board_dir)
    sp = {"running": 4, "max": 4}
    assert "Full speed: 4 of 4 agents" in ops.status_text(cfg, store, board, running=True, speed=sp)
    assert "Full speed" not in ops.status_text(cfg, store, board, running=True, speed=sp, show_speed=False)
    assert ops.all_projects_speed(None, sp) == "Full speed: 4 of 4 agents"
