"""A resolved merge survives a koi restart; releases wait for every merge in flight (T-336)."""

import pytest

from conftest import git, settle
from test_conflicts import _replace, _scenario, resolving_agent
from test_merge_land import _events


def _restart(e):
    e._parked_merge.clear()
    e._merges.clear()


def test_a_restart_during_the_tests_keeps_the_solved_conflict(cfg, tmp_path):
    cfg.commands.verify = "make test"
    e, t, remote = _scenario(cfg, tmp_path, resolving_agent(), {"app.py": _replace(1, "base\n")},
                             {"app.py": _replace(1, "feature\n")})
    e.merge(t)
    settle(e)
    _restart(e)  # while the resolver runs
    e.check_runs()  # its result is saved in the branch, and the tests start
    e.background.cancel_all(lambda key: None)
    _restart(e)  # while the tests run
    e.sync_remote(force=True)
    for _ in range(3):
        settle(e)
    assert e.board.get(t.id).status == "done" and len(e.runner.started) == 1
    assert "base and feature" in git("show", "main:app.py", cwd=remote)


def test_unmoved_base_push_failure_still_raises(cfg, tmp_path, monkeypatch):
    from koi import gitcore, gitmerge
    cfg.commands.verify = "make test"
    e, t, _ = _scenario(cfg, tmp_path, resolving_agent(), {"app.py": _replace(1, "base\n")},
                        {"app.py": _replace(1, "feature\n")})

    def boom(*a, **k):
        raise gitcore.GitError("denied")

    monkeypatch.setattr(gitmerge, "publish_merge", boom)
    e.merge(t)
    settle(e)
    e.check_runs()
    for _ in range(4):
        settle(e)
    assert e.board.get(t.id).status != "done"
    assert len(e.runner.started) == 1 or "remerge" not in " ".join(_events(e, t.id))


def test_release_gate_counts_resolver_and_parked(cfg, tmp_path):
    cfg.commands.verify = "make test"
    e, t, _ = _scenario(cfg, tmp_path, resolving_agent(), {"app.py": _replace(1, "base\n")},
                        {"app.py": _replace(1, "feature\n")})
    assert e._merges_in_flight() == []
    e.merge(t)  # resolver run active
    assert e._merges_in_flight() == [t.id]
    seen = []
    from koi import routines
    monkeypatch_report = lambda eng, name, ok, msg, *a, **k: seen.append(msg)  # noqa: E731
    orig = routines.report
    routines.report = monkeypatch_report
    try:
        e._start_release = lambda *a, **k: pytest.fail("released while a resolver works")
        e.auto_release()
    finally:
        routines.report = orig
    assert seen == [f"waiting: merge in flight ({t.id})"]
    settle(e)
    _restart(e)
    assert e._merges_in_flight() == [t.id]  # the active resolver run, from the store
    e.check_runs()
    for _ in range(8):
        settle(e)
    assert e.board.get(t.id).status == "done"
    assert e._merges_in_flight() == []
    e.board.update(t.id, status="ready_to_merge")
    e.store.set(f"merge_parked:{t.id}", '{"why": "x"}')  # parked, as another process left it
    assert e._merges_in_flight() == [t.id]

