"""T-291: a merge that waits for the conflict resolver is parked; clean tickets merge first."""

from conftest import git, settle
from test_conflicts import _commit, _replace, _roles, _scenario, resolving_agent

from koi import ops


def _clean_ticket(e, cfg, title="Clean", **meta):
    """A ready ticket whose branch (cut from the start commit) touches its own file only."""
    t = e.board.create(title, status="backlog", **{k: v for k, v in meta.items() if k == "kind"})
    branch = f"koi/{t.id}-clean"
    git("checkout", "-q", "-b", branch, "HEAD~1", cwd=cfg.repo)
    _commit(cfg.repo, {f"{t.id}.txt": "x\n"}, f"{t.id}: clean")
    git("checkout", "-q", "main", cwd=cfg.repo)
    return e.board.update(t.id, status="ready_to_merge", branch=branch)


def _setup(cfg, tmp_path):
    e, t, remote = _scenario(cfg, tmp_path, resolving_agent(), {"app.py": _replace(1, "base\n")},
                             {"app.py": _replace(1, "feature\n")})
    return e, t, _clean_ticket(e, cfg), remote


def test_clean_ticket_merges_while_the_conflicted_one_waits(cfg, tmp_path):
    e, t, clean, _ = _setup(cfg, tmp_path)
    e.store.set("paused", "1")  # the resolver cannot start
    e.sync_remote(force=True)
    settle(e)
    assert e.board.get(clean.id).status == "done"
    assert e.board.get(t.id).status == "ready_to_merge" and e.runner.started == []
    assert t.id in e._parked_merge
    later = _clean_ticket(e, cfg, "Later")  # arrives while the first one is parked
    e.sync_remote(force=True)
    settle(e)
    assert e.board.get(later.id).status == "done"
    assert f"merged while {t.id} waits" in e.board.get(later.id).path.read_text()
    assert "waiting for the conflict resolver" in ops.status_text(cfg, e.store, e.board, True)


def test_parked_ticket_retries_when_the_resolver_can_start(cfg, tmp_path):
    e, t, clean, _ = _setup(cfg, tmp_path)
    e.store.set("paused", "1")
    e.sync_remote(force=True)
    settle(e)
    e.store.set("paused", None)
    e.sync_remote(force=True)
    settle(e)
    assert _roles(e)[:1] == ["resolver"] and t.id not in e._parked_merge
    assert e.store.get(f"merge_parked:{t.id}") is None


def test_order_is_bug_then_clean_then_conflicted(cfg, tmp_path):
    e, t, clean, _ = _setup(cfg, tmp_path)
    bug = _clean_ticket(e, cfg, "Bug", kind="bug")
    base = "origin/main"
    order = [x.id for x in e._merge_order(base)]
    assert order == [bug.id, clean.id, t.id]


def test_conflict_that_disappears_merges_without_the_resolver(cfg, tmp_path):
    e, t, clean, _ = _setup(cfg, tmp_path)
    e.store.set("paused", "1")
    e.sync_remote(force=True)
    settle(e)
    # the base now takes the feature's change: the ticket's branch is in base, nothing to resolve
    git("checkout", "-q", "main", cwd=cfg.repo)
    git("merge", "-q", "--no-edit", "-X", "theirs", t.meta["branch"], cwd=cfg.repo)
    git("push", "-q", "origin", "main", cwd=cfg.repo)
    e.store.set("paused", None)
    e.sync_remote(force=True)
    settle(e)
    assert e.board.get(t.id).status == "done" and e.runner.started == []
    assert t.id not in e._parked_merge
