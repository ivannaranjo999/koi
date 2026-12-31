"""Medium builds on the medium against the strongest tier, whole tickets (T-582)."""

import datetime as dt

import pytest

from conftest import git
from koi import build_compare
from koi.board import Board
from koi.config import _build_models
from koi.store import Store


@pytest.fixture
def env(cfg):
    board = Board.for_config(cfg)
    board.ensure()
    return cfg, Store(cfg.db_path), board


def add(store, tid, model, cost, role="builder", days_ago=1, quality=1, reason="", size="medium", risk="normal", **fields):
    at = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days_ago)).isoformat(timespec="seconds")
    tool = fields.pop("tool", "claude")
    rid = store.add_run(tid, role, model, complexity=size, risk=risk, tool=tool, model_reason=reason)
    store.update_run(rid, **{"status": "finished", "cost_usd": cost, "started_at": at, "quality": quality, **fields})
    return rid


def build(board, store, model, cost, status="done", **run):
    """A ticket with one builder run, merged unless `status` says otherwise."""
    t = board.create("Job")
    board.update(t.id, status=status, **({"merged": "abc"} if status == "done" else {}))
    add(store, t.id, model, cost, **run)
    return t.id


def groups(cfg, store, board):
    (b,) = build_compare.report(cfg, store, board.tickets())
    return b, *b["groups"]


def test_a_ticket_belongs_to_the_model_that_started_it_with_all_its_costs(env):
    cfg, store, board = env
    tid = board.create("Job").id
    board.update(tid, status="done", merged="abc")
    add(store, tid, "opus", 0, outcome="limit", status="interrupted", quality=None)  # did no work
    add(store, tid, "sonnet", 1.0, quality=0, reason="explore: sonnet instead of opus")
    add(store, tid, "haiku", 0.25, role="reviewer")
    add(store, tid, "opus", 3.0, escalated=1)
    add(store, tid, "sonnet", 0.75, role="resolver")
    build(board, store, "opus", 2.0)
    b, low, top = groups(cfg, store, board)
    assert b["explored"] and (low["model"], top["model"]) == ("sonnet", "opus")
    assert (low["merged"], low["avg_cost"], low["runs_per_ticket"], low["accepted_first"]) == (1, 5.0, 2, 0)
    assert (top["merged"], top["avg_cost"], top["runs_per_ticket"], top["accepted_first"]) == (1, 2.0, 1, 1)


def test_later_bugs_add_their_cost_and_reverts_count(env):
    cfg, store, board = env
    a = build(board, store, "sonnet", 1.0)
    build(board, store, "sonnet", 1.0)
    b = build(board, store, "opus", 2.0)
    bug = board.create("Crash", f"Since {a} it crashes", kind="bug").id
    add(store, bug, "opus", 4.0, size="small")
    git("commit", "-q", "--allow-empty", "-m", f'Revert "{b}: Job (merged by koi)"', cwd=cfg.repo)
    _, low, top = groups(cfg, store, board)
    assert (low["bugs"], low["avg_bug_cost"], low["avg_total"], low["reverts"]) == (1, 2.0, 3.0, 0)
    assert (top["bugs"], top["avg_total"], top["reverts"]) == (0, 2.0, 1)


def test_reverts_are_unknown_without_git(env, tmp_path):
    cfg, store, board = env
    build(board, store, "opus", 1.0)
    cfg.repo = tmp_path / "gone"
    assert groups(cfg, store, board)[2]["reverts"] is None


def test_other_work_is_left_out(env):
    cfg, store, board = env
    for run in ({"risk": "sensitive"}, {"size": "small"}, {"size": "large"}, {"escalated": 1}, {"fallback": 1},
                {"reason": "fixed by ticket"}, {"reason": "fixed by builder config"}, {"role": "uiux"}, {"days_ago": 40}):
        build(board, store, "opus", 1.0, **run)
    build(board, store, "haiku", 1.0)
    split = build(board, store, "opus", 1.0, status="split")
    assert build_compare.report(cfg, store, board.tickets()) == []
    part = build(board, store, "opus", 1.0)
    board.update(part, parent=split)
    board.update(split, status="done")  # all its parts are
    board.update(build(board, store, "opus", 1.0, status="backlog"), status="done", resolution="not_a_bug")
    _, _, top = groups(cfg, store, board)
    assert (top["merged"], top["open"], top["dropped"]) == (1, 0, 0)


def test_unfinished_and_dropped_tickets_show_but_are_no_average(env):
    cfg, store, board = env
    build(board, store, "opus", 1.0)
    build(board, store, "opus", 50.0, status="in_progress", quality=0)
    build(board, store, "opus", 50.0, status="dropped", quality=0)
    _, low, top = groups(cfg, store, board)
    assert (top["merged"], top["open"], top["dropped"], top["avg_cost"], top["accepted_first"]) == (1, 1, 1, 1.0, 1)
    assert (low["merged"], low["avg_cost"], low["avg_total"]) == (0, None, None)


def test_period_starts_with_the_first_tried_medium_build(env):
    cfg, store, board = env
    build(board, store, "opus", 9.0, days_ago=20)
    build(board, store, "sonnet", 1.0, days_ago=10, reason="explore: sonnet instead of opus")
    build(board, store, "opus", 2.0, days_ago=5)
    add(store, "T-900", "haiku", 1.0, role="reviewer", days_ago=60, reason="explore: haiku instead of sonnet")
    add(store, "T-901", "haiku", 1.0, days_ago=60, size="small", reason="explore: haiku instead of sonnet")
    b, _, top = groups(cfg, store, board)
    assert b["explored"] and (top["merged"], top["avg_cost"]) == (1, 2.0)


def seed(board, store, low, top, n=5, m=5):
    for model, cost, count in (("sonnet", low, n), ("opus", top, m)):
        for _ in range(count):
            build(board, store, model, cost)


def test_too_few_tickets_give_the_missing_number(env):
    cfg, store, board = env
    seed(board, store, 1.0, 2.0, n=2)
    b, *_ = groups(cfg, store, board)
    assert not b["enough"] and b["command"] is None
    assert b["result"].endswith("too few merged tickets to compare, still needed: sonnet 3 more.")


@pytest.mark.parametrize("low, top, routed, command, words", [
    (1.0, 2.0, None, True, "costs $1.00 less than one started on opus"),
    (3.0, 2.0, None, False, "costs $1.00 more than one started on opus"),
    (2.0, 2.0, None, False, "costs as much as one started on opus"),
    (1.0, 2.0, "medium", False, "Keep the current setting."),
    (3.0, 2.0, "medium", False, "koi does not switch by itself."),
])
def test_result(env, low, top, routed, command, words):
    cfg, store, board = env
    cfg.models = _build_models({"quality_bias": "quality", **({"routing": {"builder": {"medium": routed}}} if routed else {})})
    seed(board, store, low, top)
    before = repr(cfg.models)
    b, *_ = groups(cfg, store, board)
    assert b["enough"] and words in b["result"] and "first hint from 5 and 5 tickets" in b["result"]
    assert b["command"] == (build_compare.COMMAND if command else None)
    assert ("Keep the current setting." in b["result"]) == (not command and "by itself" not in words)
    assert repr(cfg.models) == before


def test_enough_tickets_are_no_hint(env):
    cfg, store, board = env
    seed(board, store, 1.0, 2.0, n=20, m=20)
    assert "hint" not in groups(cfg, store, board)[0]["result"]


def test_unknown_costs_are_not_free(env):
    cfg, store, board = env
    seed(board, store, 0, 2.0)
    b, low, _ = groups(cfg, store, board)
    assert low["avg_cost"] is None and b["command"] is None and "cannot compare" in b["result"]


def test_no_data_or_one_model_shows_nothing(env):
    cfg, store, board = env
    assert build_compare.report(cfg, store, board.tickets()) == []
    build(board, store, "gpt", 1.0, tool="codex")  # koi has no names for its tiers
    build(board, store, "opus", 1.0)
    cfg.models.medium = "opus"
    assert build_compare.report(cfg, store, board.tickets()) == []
