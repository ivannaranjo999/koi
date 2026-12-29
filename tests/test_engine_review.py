"""Reviewer verdicts and sync/merge conflicts."""

import datetime as dt
import pytest

from koi import gitmerge, gitremote
from koi.engine import Engine
from koi.store import Store

from conftest import FakeRunner, git
from engine_helpers import happy_agent, make_engine, run_until_quiet


def test_review_changes_requested_goes_back_to_the_builder(cfg):
    verdicts = ["changes_requested", "approve"]
    e = make_engine(cfg, lambda role, spec: happy_agent(role, spec, verdicts))
    t = e.board.create("Add feature")
    run_until_quiet(e)
    assert e.board.get(t.id).status == "ready_to_merge"
    roles = [r for r, _ in e.runner.started]
    assert roles == ["builder", "reviewer", "builder", "reviewer"]


def test_sync_sends_conflicting_branch_back_to_programmer(cfg):
    e = make_engine(cfg, happy_agent)
    ok = e.board.create("Ok")
    run_until_quiet(e)
    assert e.board.get(ok.id).status == "ready_to_merge"
    cfg.git.auto_merge = False
    branch = e.board.get(ok.id).meta["branch"]
    if gitmerge.merges_cleanly(cfg.repo, branch, "refs/heads/main") is None:
        pytest.skip("git merge-tree --write-tree needs git >= 2.38")
    e.sync_remote(force=True)
    assert e.board.get(ok.id).status == "ready_to_merge"  # clean: unchanged
    (cfg.repo / "feature.py").write_text("print('other')\n")
    git("add", ".", cwd=cfg.repo)
    git("commit", "-q", "-m", "main change", cwd=cfg.repo)
    e.sync_remote(force=True)
    t = e.board.get(ok.id)
    assert t.status == "in_progress"
    assert "rebase onto main" in t.text()


def test_publish_reuses_existing_pr(cfg, monkeypatch):
    e = make_engine(cfg, happy_agent)
    cfg.git.push = True
    cfg.git.open_pr = True
    t = e.board.create("P", pr="https://example/pr/1", branch="koi/x")
    t = e.board.get(t.id)
    calls = []
    monkeypatch.setenv("GITHUB_TOKEN", "x")
    monkeypatch.setattr(gitremote, "has_remote", lambda *a: True)
    monkeypatch.setattr(gitremote, "push", lambda *a: calls.append("push"))
    monkeypatch.setattr(gitremote, "github_slug", lambda *a: "o/r")
    monkeypatch.setattr(gitremote, "open_pr", lambda *a: calls.append("pr") or "new")
    e.publish(t)
    assert calls == ["push"]


# ---- T-186: a base that keeps moving is a race, not a failure
def _review_ticket_with_conflict_setup(cfg):
    e = make_engine(cfg, happy_agent)
    ok = e.board.create("Ok")
    run_until_quiet(e)
    cfg.git.auto_merge = False
    branch = e.board.get(ok.id).meta["branch"]
    if gitmerge.merges_cleanly(cfg.repo, branch, "refs/heads/main") is None:
        pytest.skip("git merge-tree --write-tree needs git >= 2.38")
    return e, ok.id


def _move_base(cfg, n):
    (cfg.repo / "feature.py").write_text(f"print('other {n}')\n")
    git("add", ".", cwd=cfg.repo)
    git("commit", "-q", "-m", f"main change {n}", cwd=cfg.repo)


def test_base_moving_twice_in_review_is_not_counted(cfg):
    e, tid = _review_ticket_with_conflict_setup(cfg)
    for n in range(1, 5):
        e.board.update(tid, status="review")
        _move_base(cfg, n)
        e.sync_remote(force=True)
        t = e.board.get(tid)
        assert t.status == "in_progress"
        assert int(t.meta.get("conflicts") or 0) == (1 if n else 0)  # only the first one counts


def test_conflict_on_unchanged_base_is_counted_until_the_limit(cfg):
    e, tid = _review_ticket_with_conflict_setup(cfg)
    _move_base(cfg, 1)
    for n in range(1, cfg.limits.max_conflict_retries):
        e.board.update(tid, status="review")
        e.sync_remote(force=True)
        assert e.board.get(tid).status == "in_progress"
        assert int(e.board.get(tid).meta["conflicts"]) == n
    e.board.update(tid, status="review")
    e.sync_remote(force=True)
    assert e.board.get(tid).status == "needs_human"


def test_uncounted_races_have_a_hard_cap(cfg):
    e, tid = _review_ticket_with_conflict_setup(cfg)
    cap = 3 * cfg.limits.max_conflict_retries
    for n in range(1, cap + 2):
        e.board.update(tid, status="review")
        _move_base(cfg, n)
        e.sync_remote(force=True)
        if e.board.get(tid).status == "needs_human":
            break
    assert e.board.get(tid).status == "needs_human"
    assert n == cap + 1  # first conflict counted, then `cap` races


def test_resolver_on_leaves_review_conflicts_to_merge(cfg):
    e, tid = _review_ticket_with_conflict_setup(cfg)
    cfg.git.auto_merge = True
    cfg.limits.conflict_resolver = True
    e.board.update(tid, status="review")
    _move_base(cfg, 1)
    e.sync_remote(force=True)
    assert e.board.get(tid).status == "review"


def test_unknown_reset_warns_once_until_known_again(cfg):
    from koi import usage as usage_mod
    from koi.budget import SubscriptionBudget
    from koi.store import Store
    u = usage_mod.Usage(session=usage_mod.Window(20, None), subscription=True)
    cfg.billing.pace = "even"
    store = Store(cfg.db_path)
    budget = SubscriptionBudget(cfg, store, fetch=lambda: u, max_age_s=0)
    e = Engine(cfg, runner=FakeRunner(lambda r, s: None), budget=budget)

    def timing_events():
        return [ev for ev in e.store.events(limit=100) if ev["kind"] == "usage_timing"]

    for _ in range(3):
        e.note_gate(budget.gate())
    assert len(timing_events()) == 1
    u.session.resets = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=2)
    e.note_gate(budget.gate())
    u.session.resets = None
    e.note_gate(budget.gate())
    assert len(timing_events()) == 2
