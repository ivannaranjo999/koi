"""Pipeline comparison (no AI): grouping by the `pipeline` label, split units, reverts, the label at run start."""

import pytest

from koi import overhead, pipeline_compare
from koi.board import Board
from koi.store import Store
from koi.views import cost as cost_view
from koi.workflow import preset

from conftest import git
from engine_helpers import _planned, happy_agent, make_engine, run_until_quiet


@pytest.fixture
def env(cfg):
    return Store(cfg.db_path), Board(cfg.board_dir)


def run(store, tid, cost, start="2026-01-02T00:00:00+00:00"):
    rid = store.add_run(tid, "programmer", "sonnet")
    store.update_run(rid, cost_usd=cost, status="finished", started_at=start)


def mk(board, status="done", **meta):
    t = board.create("t", **meta)
    board.update(t.id, status=status)
    return t.id


def revert(repo, subject):
    git("commit", "--allow-empty", "-q", "-m", subject, cwd=repo)


def seed(store, board):
    """`lean` is a name koi no longer has: old tickets keep the label they got."""
    old = mk(board, bounces=2)
    lean = mk(board, pipeline="lean", replans=1)
    parent = mk(board, pipeline="lean", bounces=1)
    child = mk(board, parent=parent, pipeline="lean", docs_bounces=1)
    open_ = mk(board, status="review", pipeline="lean")
    for tid, cost in ((old, 3.0), (lean, 1.0), (parent, 0.5), (child, 1.5), (child, 1.0), (open_, 9.0)):
        run(store, tid, cost)
    return old, lean, parent, child


def test_groups_split_units_and_reverts(env, repo):
    store, board = env
    old, _, _, child = seed(store, board)
    revert(repo, f'Revert "{child}: thing (merged by koi)"')
    revert(repo, f'Revert "{old}: thing"')
    revert(repo, f"{old}: mentions Revert in passing")
    revert(repo, f'Revert "{old}0: another ticket"')

    rep = pipeline_compare.report(store, board, repo, work_branch="main")

    assert set(rep) == {"lean", pipeline_compare.UNLABELLED}
    g = rep["lean"]
    assert (g["tickets"], g["cost"], g["avg_cost"], g["runs_per_ticket"]) == (2, 4.0, 2.0, 2.0)
    assert (g["bounces"], g["docs_bounces"], g["replans"], g["reverts"]) == (0.5, 0.5, 0.5, 1)
    u = rep[pipeline_compare.UNLABELLED]
    assert (u["tickets"], u["avg_cost"], u["bounces"], u["reverts"]) == (1, 3.0, 2.0, 1)


def test_period_selects_units_but_counts_their_whole_cost(env, repo):
    store, board = env
    tid, stale = mk(board), mk(board, pipeline="lean")
    run(store, tid, 1.0, "2026-01-01T00:00:00+00:00")
    run(store, tid, 2.0, "2026-03-01T00:00:00+00:00")
    run(store, stale, 5.0, "2026-01-01T00:00:00+00:00")
    rep = pipeline_compare.report(store, board, repo, "2026-02-01", "main")
    assert set(rep) == {pipeline_compare.UNLABELLED}
    assert rep[pipeline_compare.UNLABELLED]["cost"] == 3.0


@pytest.mark.parametrize("where,branch", [("nowhere", "main"), (None, "no-such-branch")])
def test_unreadable_repo_gives_na(env, repo, tmp_path, where, branch):
    store, board = env
    seed(store, board)
    rep = pipeline_compare.report(store, board, tmp_path / where if where else repo, work_branch=branch)
    assert rep["lean"]["reverts"] is None
    assert pipeline_compare.table_rows(rep)[0][-1] == "n/a"


def test_overhead_prints_the_table_only_with_done_tickets(env, repo):
    store, board = env
    run(store, "T-099", 1.0)
    empty = overhead.report(store, board, repo=repo, work_branch="main")
    assert empty["pipelines"] == {}
    period = {"period": "all", "since": None}
    assert "PIPELINE" not in cost_view.overhead({**period, **empty})
    seed(store, board)
    rep = overhead.report(store, board, repo=repo, work_branch="main")
    text = cost_view.overhead({**period, **rep})
    assert "PIPELINE" in text and pipeline_compare.UNLABELLED in text


def test_first_run_labels_the_ticket_once(cfg):
    engine = make_engine(cfg, happy_agent)
    fresh = _planned(engine)
    kept = _planned(engine)
    engine.board.update(kept.id, pipeline="solo")
    run_until_quiet(engine)
    assert engine.board.get(fresh.id).meta["pipeline"] == "default"
    assert engine.board.get(kept.id).meta["pipeline"] == "solo"

    engine.cfg.workflow = preset("design")
    engine._label_pipeline(engine.board.get(fresh.id))
    assert engine.board.get(fresh.id).meta["pipeline"] == "default"


def test_split_parts_inherit_the_label(cfg, tmp_path):
    engine = make_engine(cfg, happy_agent)
    parent = engine.board.create("Big", pipeline="lean")
    part = tmp_path / "01-part.md"
    part.write_text("---\ntitle: part\n---\nbody\n")
    [child] = engine._import_tickets(parent, [part])
    assert engine.board.get(child).meta["pipeline"] == "lean"
