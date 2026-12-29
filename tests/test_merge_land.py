"""When the base moves during a merge it starts over without AI; the test result counts unless files overlap."""

from conftest import git, settle
from test_conflicts import _commit, _replace, _scenario, resolving_agent


def _events(e, tid):
    return [r["message"] for r in e.store.events(200) if r["ticket_id"] == tid]


def test_rejected_push_is_merged_and_tested_again(cfg, tmp_path, monkeypatch):
    from koi import gitmerge
    cfg.commands.verify = "make test"
    e, t, remote = _scenario(cfg, tmp_path, resolving_agent(), {"app.py": _replace(1, "base\n")},
                             {"app.py": _replace(5, "feature\n")})
    real, calls = gitmerge.publish_merge, []

    def racing(host, ws, sha, rem, branch):
        if not calls:  # someone else pushes first
            calls.append(1)
            _commit(cfg.repo, {"other.txt": "x\n"}, "elsewhere")
            git("push", "-q", "origin", "main", cwd=cfg.repo)
        return real(host, ws, sha, rem, branch)

    monkeypatch.setattr(gitmerge, "publish_merge", racing)
    e.merge(t)
    for _ in range(6):
        settle(e)
    assert e.board.get(t.id).status == "done"
    assert len(e.runner.verified) == 2 and e.runner.started == []  # what lands is tested; no resolver
    assert "other.txt" in git("ls-tree", "-r", "--name-only", "main", cwd=remote)


def _race_once(cfg, monkeypatch, change):
    from koi import gitmerge
    real, calls = gitmerge.publish_merge, []

    def racing(host, ws, sha, rem, branch):
        if not calls:
            calls.append(1)
            _commit(cfg.repo, change, "elsewhere")
            git("push", "-q", "origin", "main", cwd=cfg.repo)
        return real(host, ws, sha, rem, branch)

    monkeypatch.setattr(gitmerge, "publish_merge", racing)


def test_resolved_merge_is_kept_when_the_base_moves(cfg, tmp_path, monkeypatch):
    cfg.commands.verify = "make test"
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
    assert len(e.runner.verified) == 2  # the code that lands is tested again
    assert "base moved" in " ".join(_events(e, t.id))
    assert "other.txt" in git("ls-tree", "-r", "--name-only", "main", cwd=remote)
    assert "base and feature" in git("show", "main:app.py", cwd=remote)


def test_resolved_merge_kept_with_overlap_retests_without_resolver(cfg, tmp_path, monkeypatch):
    cfg.commands.verify = "make test"
    e, t, remote = _scenario(cfg, tmp_path, resolving_agent(), {"app.py": _replace(1, "base\n")},
                             {"app.py": _replace(1, "feature\n")})
    _race_once(cfg, monkeypatch, {"app.py": _replace(1, "base\n").replace("line 10\n", "other\n")})
    assert e.merge(t) is False  # the resolver runs
    settle(e)
    e.check_runs()
    for _ in range(8):
        settle(e)
    assert e.board.get(t.id).status == "done"
    assert len(e.runner.started) == 1
    assert len(e.runner.verified) == 2
    assert "other" in git("show", "main:app.py", cwd=remote) and "feature" in git("show", "main:app.py", cwd=remote)
