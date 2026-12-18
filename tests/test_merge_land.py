"""Landing one at a time: a moved tip is re-merged without AI; the test result is reused unless files overlap."""

import threading

from conftest import git, settle
from test_conflicts import _commit, _replace, _scenario, resolving_agent
from test_merge_parked import _clean_ticket


def _edit_ticket(e, cfg, title, change):
    t = e.board.create(title, status="backlog")
    branch = f"koi/{t.id}-edit"
    git("checkout", "-q", "-b", branch, "HEAD~1", cwd=cfg.repo)
    _commit(cfg.repo, change, f"{t.id}: edit")
    git("checkout", "-q", "main", cwd=cfg.repo)
    return e.board.update(t.id, status="ready_to_merge", branch=branch)


def _two(cfg, tmp_path, make_second):
    cfg.git.verify_command = "make test"
    cfg.limits.max_background = 2
    e, t, remote = _scenario(cfg, tmp_path, resolving_agent(), {"app.py": _replace(1, "base\n")},
                             {"app.py": _replace(5, "feature\n")})
    e.runner.command_gate = threading.Event()
    second = make_second(e, cfg)
    return e, [t, second], remote


def _land_all(e):
    e.sync_remote(force=True)
    e.runner.command_gate.set()
    for _ in range(8):
        settle(e)


def _events(e, tid):
    return [r["message"] for r in e.store.events(200) if r["ticket_id"] == tid]


def test_tip_moved_no_overlap_reuses_the_test_result(cfg, tmp_path):
    e, ts, remote = _two(cfg, tmp_path, lambda e, cfg: _clean_ticket(e, cfg, "Clean"))
    _land_all(e)
    assert [e.board.get(x.id).status for x in ts] == ["done", "done"]
    assert len(e.runner.verified) == 2  # one run each: the second one was not tested again
    assert e.runner.started == []  # no resolver, no AI
    assert "test result reused" in " ".join(_events(e, ts[1].id) + _events(e, ts[0].id))
    log = git("log", "--format=%s", "main", cwd=remote)
    assert all(x.id in log for x in ts)


def test_tip_moved_with_overlap_runs_the_tests_again(cfg, tmp_path):
    e, ts, remote = _two(cfg, tmp_path, lambda e, cfg: _edit_ticket(e, cfg, "Edit", {"app.py": _replace(9, "other\n")}))
    _land_all(e)
    assert [e.board.get(x.id).status for x in ts] == ["done", "done"]
    assert len(e.runner.verified) == 3  # the second landed on a tip that touched the same file: tested again
    assert e.runner.started == []  # clean re-merge: no resolver
    assert "other" in git("show", "main:app.py", cwd=remote) and "feature" in git("show", "main:app.py", cwd=remote)


def test_rejected_push_is_remerged_not_redone(cfg, tmp_path, monkeypatch):
    from koi import gitops
    cfg.git.verify_command = "make test"
    e, t, remote = _scenario(cfg, tmp_path, resolving_agent(), {"app.py": _replace(1, "base\n")},
                             {"app.py": _replace(5, "feature\n")})
    real, calls = gitops.publish_merge, []

    def racing(host, ws, sha, rem, branch):
        if not calls:  # someone else pushes first
            calls.append(1)
            _commit(cfg.repo, {"other.txt": "x\n"}, "elsewhere")
            git("push", "-q", "origin", "main", cwd=cfg.repo)
        return real(host, ws, sha, rem, branch)

    monkeypatch.setattr(gitops, "publish_merge", racing)
    e.merge(t)
    for _ in range(6):
        settle(e)
    assert e.board.get(t.id).status == "done"
    assert len(e.runner.verified) == 1 and e.runner.started == []  # no second test run, no resolver
    assert "other.txt" in git("ls-tree", "-r", "--name-only", "main", cwd=remote)


def _race_once(cfg, monkeypatch, change):
    from koi import gitops
    real, calls = gitops.publish_merge, []

    def racing(host, ws, sha, rem, branch):
        if not calls:
            calls.append(1)
            _commit(cfg.repo, change, "elsewhere")
            git("push", "-q", "origin", "main", cwd=cfg.repo)
        return real(host, ws, sha, rem, branch)

    monkeypatch.setattr(gitops, "publish_merge", racing)


def test_resolved_merge_is_kept_when_the_base_moves(cfg, tmp_path, monkeypatch):
    cfg.git.verify_command = "make test"
    e, t, remote = _scenario(cfg, tmp_path, resolving_agent(), {"app.py": _replace(1, "base\n")},
                             {"app.py": _replace(1, "feature\n")})
    _race_once(cfg, monkeypatch, {"other.txt": "x\n"})
    assert e.merge(t) is False  # the resolver runs
    settle(e)
    e.check_runs()
    for _ in range(8):
        settle(e)
    assert e.board.get(t.id).status == "done"
    assert len(e.runner.started) == 1  # the resolver ran once, not again
    assert len(e.runner.verified) == 1  # no re-test: no overlap
    assert "resolved merge kept" in " ".join(_events(e, t.id))
    assert "other.txt" in git("ls-tree", "-r", "--name-only", "main", cwd=remote)
    assert "base and feature" in git("show", "main:app.py", cwd=remote)


def test_resolved_merge_kept_with_overlap_retests_without_resolver(cfg, tmp_path, monkeypatch):
    cfg.git.verify_command = "make test"
    e, t, remote = _scenario(cfg, tmp_path, resolving_agent(), {"app.py": _replace(1, "base\n")},
                             {"app.py": _replace(1, "feature\n")})
    _race_once(cfg, monkeypatch, {"app.py": _replace(9, "other\n")})
    assert e.merge(t) is False  # the resolver runs
    settle(e)
    e.check_runs()
    for _ in range(8):
        settle(e)
    assert e.board.get(t.id).status == "done"
    assert len(e.runner.started) == 1
    assert len(e.runner.verified) == 2
    assert "other" in git("show", "main:app.py", cwd=remote) and "feature" in git("show", "main:app.py", cwd=remote)


def test_kept_flag_does_not_leak_into_a_later_clean_merge(cfg, tmp_path, monkeypatch):
    cfg.git.verify_command = "make test"
    e, t, _ = _scenario(cfg, tmp_path, resolving_agent(), {"app.py": _replace(1, "base\n")},
                        {"app.py": _replace(1, "feature\n")})
    _race_once(cfg, monkeypatch, {"other.txt": "x\n"})
    e.merge(t)
    settle(e)
    e.check_runs()
    for _ in range(8):
        settle(e)
    assert e.board.get(t.id).status == "done"
    assert t.id not in e._kept_resolution
