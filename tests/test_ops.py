"""Operator commands in koi.ops: plain strings, no printing."""

import os
import subprocess
import sys

import pytest

from koi.workflow import parse_workflow
from koi.views import cost as cost_view
from koi import ops
from koi.board import Board
from koi.store import Store


@pytest.fixture
def env(cfg):
    return cfg, Store(cfg.db_path), Board(cfg.board_dir)


def test_status_is_short_lines_with_counts(env):
    cfg, store, board = env
    board.create("Open one")
    board.create("Finished one", status="done")
    lines = ops.status_text(cfg, store, board, running=True).splitlines()
    assert lines[0] == "koi test  ● running 0/2   needs you 0" and lines[-1] == "open tickets 1"
    assert "Finished one" not in "\n".join(lines) and all(len(ln) <= 60 for ln in lines)
    assert ops.status_text(cfg, store, board, running=False).startswith("koi test  ‖ stopped 0/2")


def test_status_groups_what_waits_and_lists_what_runs(env):
    import json

    cfg, store, board = env
    run = board.create("Running one", status="in_progress")
    waits = [board.create(f"w{i}", status="planned").id for i in range(3)]
    entries = [{"id": i, "reasons": [{"code": "same_files"}]} for i in waits]
    store.set("queue", json.dumps({"running": [{"id": run.id, "role": "programmer"}],
                                   "waiting": [{"code": "same_files", "entries": entries}]}))
    out = ops.status_text(cfg, store, board, running=True)
    assert f"▸ {run.id} programmer · Running one" in out and "waiting:\n· same files 3" in out
    assert "▸" not in ops.status_text(cfg, store, board, running=False)


def test_status_caps_the_needs_list(env):
    cfg, store, board = env
    for i in range(9):
        board.create(f"t{i}", status="needs_human")
    out = ops.status_text(cfg, store, board, running=True)
    assert out.count("\n! T-") == 5 and "+4 more: koi todo" in out


def test_status_empty_board(env):
    cfg, store, board = env
    assert "no open tickets" in ops.status_text(cfg, store, board, True)


def test_status_without_a_usage_reading(env):
    cfg, store, board = env
    lines = ops.status_text(cfg, store, board, True).splitlines()
    assert lines.count("usage ? · no reading yet") == 1
    assert not any(ln.startswith(("session", "week", "today", "month")) for ln in lines)


def test_status_shows_api_spend_with_the_state_of_koi_status(env):
    from koi.views import status as status_view

    cfg, store, board = env
    cfg.billing.mode, cfg.billing.per_day_usd, cfg.billing.per_month_usd = "api", 2.0, 50.0
    store.update_run(store.add_run("T-1", "programmer", "sonnet"), cost_usd=2.5)
    lines = ops.status_text(cfg, store, board, True).splitlines()
    assert "today $2.50 of $2.00 · stop" in lines and "month $2.50 of $50.00 · ok" in lines
    assert not any(ln.startswith("usage") for ln in lines)
    today, month = status_view.spend(cfg, store).splitlines()
    assert "stop" in today and "$2.50 of $2.00" in today and "ok" in month and "$2.50 of $50.00" in month


def test_status_names_a_broken_ticket_file_with_its_fix(env):
    from koi.textfmt import plain

    cfg, store, board = env
    cfg.board_dir.mkdir(parents=True, exist_ok=True)
    (cfg.board_dir / "T-900-broken.md").write_text("no header\n")
    (bad,) = board.broken()
    out = ops.status_text(cfg, store, board, True)
    assert "✗ " in out and out.count(f"→ {plain(bad.hint)}") == 1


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
    assert ops.retry(board, t.id, to="in_progress") == f"{t.id} moved to in_progress"
    own = parse_workflow([{"id": "testing", "roles": ["my-tester"]}, {"id": "done", "kind": "automatic"}])
    assert ops.retry(board, t.id, to="testing") == f"{t.id} moved to planned"  # the default workflow has no such stage
    assert ops.retry(board, t.id, to="testing", workflow=own) == f"{t.id} moved to testing"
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
    import datetime as dt

    from koi import usage as usage_mod

    soon = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1)
    out = ops.usage_text(usage_mod.Usage(session=usage_mod.Window(10, soon), subscription=True))
    assert out.startswith("session 10% · ") and len(out.splitlines()) == 1
    assert "Could not read" in ops.usage_text(None)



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
    store.event("merge", "kind=none", "T-1")
    store.event("conflict", "resolution=auto files=CHANGELOG.md union", "T-2")
    rid = store.add_run("T-3", "resolver", "haiku")
    store.update_run(rid, cost_usd=0.10)
    store.event("conflict", "resolution=resolver files=a.py,b.py run=1 cost=$0.10", "T-3")
    store.event("conflict", "resolution=resolver files=a.py failed: markers left", "T-4")  # a failed try
    store.event("conflict", "resolution=programmer files=c.py resolver_tries=0", "T-5")
    rid = store.add_run("T-5", "programmer", "sonnet")  # after the handoff
    store.update_run(rid, cost_usd=0.50)
    tot = ops.conflict_totals(store)
    assert {k: v["count"] for k, v in tot.items()} == {"none": 1, "auto": 1, "resolver": 1, "programmer": 1}
    assert tot["resolver"]["cost"] == pytest.approx(0.10) and tot["programmer"]["cost"] == pytest.approx(0.50)
    assert tot["none"]["cost"] == 0 and tot["auto"]["cost"] == 0
    text = cost_view.render(cost_view.data(cfg, store, board, "month"))
    assert "MERGES, BY HOW CONFLICTS" in text and "resolver" in text and "$0.50" in text
    assert "resolver 1 ($0.10), programmer 1 ($0.50)" in cost_view.phone(cost_view.data(cfg, store, board, "month"))
    assert "resolved by resolver, $0.10 in a.py, b.py" in ops.resolution_text(store.resolutions(ticket_id="T-3")[0])
    board.create("x")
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
    assert msg == "T-1 created as a bug; the planner picks it up next"
    ops.create_goal(board, "Nicer export")
    kinds = {t.title: t.kind for t in board.tickets()}
    assert kinds == {"Crash on save": "bug", "Nicer export": "feature"}


def test_set_kind_marks_bug_and_logs(env):
    _, _, board = env
    t = board.create("Login fails")
    assert ops.set_kind(board, t.id, "bug") == "T-1 marked as bug"
    got = board.get(t.id)
    assert got.kind == "bug" and "human: kind -> bug" in got.body


def test_status_says_reset_unknown(env):
    from koi import usage as usage_mod

    cfg, store, board = env
    u = usage_mod.Usage(session=usage_mod.Window(40, None), subscription=True)
    assert "session 40% · slow · reset unknown" in ops.status_text(cfg, store, board, True, usage=u).splitlines()


def test_status_says_why_fewer_agents_run(env):
    cfg, store, board = env
    gi = {"kind": "slow_band", "allowed": 1, "max": 3, "message": "Slowed to 1 of 3 agents: usage high",
          "setting": "billing.slow_band", "resume_at": None, "window": "week", "line": 90}
    lines = ops.status_text(cfg, store, board, True, gate_info=gi).splitlines()
    assert lines[1] == "fewer agents: usage line"
    assert "fewer agents" not in ops.status_text(cfg, store, board, True)


@pytest.mark.parametrize("states, said", [(("?", "ok"), True), (("slow", "ok"), False), (("stop", "?"), False)])
def test_status_and_koi_status_agree_when_a_window_explains_fewer_agents(env, states, said):
    from koi.views import status as status_view

    cfg, store, board = env
    gi = {"kind": "slow_band", "allowed": 1, "max": 3, "message": "Slowed to 1 of 3 agents: usage high",
          "setting": "billing.slow_band", "resume_at": None, "window": "week", "line": 90}
    windows = [{"name": n, "pct": None if s == "?" else 50, "resets": None, "state": s}
               for n, s in zip(("session", "week"), states)]
    speed = {"windows": windows}
    chat = ops.status_text(cfg, store, board, True, gate_info=gi, speed=speed)
    info = status_view.speed_of(cfg, [], gi, speed, None)
    top = status_view.header(cfg.name, True, None, info, status_view.bars_of(cfg, None, speed), 0)
    assert ("fewer agents: usage line" in chat, "usage line" in top) == (said, said)


@pytest.mark.parametrize("module", ["ops_status", "ops_brain", "ops_cost", "ops"])
def test_ops_modules_import_on_their_own(module):
    """The engine imports ops, so a new import at the top of one of its parts can close a cycle."""
    r = subprocess.run([sys.executable, "-c", f"import koi.{module}"], capture_output=True, text=True,
                       env={**os.environ, "PYTHONPATH": os.pathsep.join(p for p in sys.path if p)})
    assert r.returncode == 0, r.stderr
