"""A resolved merge survives a koi restart; releases wait for every merge in flight (T-336)."""

import pytest

from conftest import git, settle
from test_conflicts import _replace, _scenario, resolving_agent
from test_merge_land import _events, _race_once


def _restart(e):
    e._prep_base.clear()
    e._kept_resolution.clear()
    e._parked_merge.clear()
    e._merges.clear()


def _run(cfg, tmp_path, monkeypatch, drop_ctx):
    cfg.git.verify_command = "make test"
    e, t, remote = _scenario(cfg, tmp_path, resolving_agent(), {"app.py": _replace(1, "base\n")},
                             {"app.py": _replace(1, "feature\n")})
    _race_once(cfg, monkeypatch, {"other.txt": "x\n"})
    assert e.merge(t) is False  # the resolver runs
    assert e.store.get(f"merge_ctx:{t.id}")
    settle(e)
    _restart(e)
    if drop_ctx:
        e.store.set(f"merge_ctx:{t.id}", None)
    e.check_runs()
    for _ in range(8):
        settle(e)
    return e, t, remote


@pytest.mark.parametrize("drop_ctx", [False, True])
def test_restart_between_resolver_and_push_keeps_the_resolution(cfg, tmp_path, monkeypatch, drop_ctx):
    e, t, remote = _run(cfg, tmp_path, monkeypatch, drop_ctx)
    assert e.board.get(t.id).status == "done"
    assert len(e.runner.started) == 1
    assert "resolved merge kept" in " ".join(_events(e, t.id))
    assert "other.txt" in git("ls-tree", "-r", "--name-only", "main", cwd=remote)
    assert e.store.get(f"merge_ctx:{t.id}") is None


def test_unmoved_base_push_failure_still_raises(cfg, tmp_path, monkeypatch):
    from koi import gitops
    cfg.git.verify_command = "make test"
    e, t, _ = _scenario(cfg, tmp_path, resolving_agent(), {"app.py": _replace(1, "base\n")},
                        {"app.py": _replace(1, "feature\n")})

    def boom(*a, **k):
        raise gitops.GitError("denied")

    monkeypatch.setattr(gitops, "publish_merge", boom)
    e.merge(t)
    settle(e)
    e.check_runs()
    for _ in range(4):
        settle(e)
    assert e.board.get(t.id).status != "done"
    assert len(e.runner.started) == 1 or "remerge" not in " ".join(_events(e, t.id))


def test_release_gate_counts_resolver_and_parked(cfg, tmp_path):
    cfg.git.verify_command = "make test"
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
        e.release = lambda *a, **k: pytest.fail("released while a resolver works")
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

