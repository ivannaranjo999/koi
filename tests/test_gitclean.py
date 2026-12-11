"""T-146: zero-AI idle git upkeep: refresh in-flight branches, delete merged koi/T-* branches, prune."""

import os
import time

from conftest import git
from test_engine import happy_agent, make_engine
from test_integrate_early import _branch, _setup

from koi import gitclean, gitops


def _merged_branch(cfg, name):
    """A branch with one commit, merged into main (fast-forward), back on main."""
    git("checkout", "-q", "-b", name, "main", cwd=cfg.repo)
    (cfg.repo / f"{name.replace('/', '_')}.txt").write_text("x\n")
    git("add", ".", cwd=cfg.repo)
    git("commit", "-qm", f"{name} work", cwd=cfg.repo)
    git("checkout", "-q", "main", cwd=cfg.repo)
    git("merge", "-q", "--ff-only", name, cwd=cfg.repo)


def _heads(repo):
    return set(git("for-each-ref", "--format=%(refname:short)", "refs/heads", cwd=repo).split())


def test_cleanup_deletes_only_merged_koi_ticket_branches(cfg, tmp_path):
    bare = _setup(cfg, tmp_path)
    _merged_branch(cfg, "koi/T-001-x")
    _merged_branch(cfg, "koi/T-003-open")
    _merged_branch(cfg, "feature/foo")
    _branch(cfg, "koi/T-002-y", {2: "unmerged"})
    git("branch", "koi/dev", "main", cwd=cfg.repo)
    for b in ("koi/T-001-x", "koi/T-002-y", "koi/T-003-open", "feature/foo"):
        git("push", "-q", "origin", b, cwd=cfg.repo)
    res = gitclean.cleanup(cfg.repo, "origin", "main", {"koi/dev", "main"}, cfg.runs_dir, {"T-003"}, set())
    assert res["branches"] == ["koi/T-001-x"] and not res["errors"]
    assert _heads(cfg.repo) == {"main", "koi/dev", "koi/T-002-y", "koi/T-003-open", "feature/foo"}
    remote = set(git("for-each-ref", "--format=%(refname:short)", "refs/heads", cwd=bare).split())
    assert "koi/T-001-x" not in remote and "koi/T-002-y" in remote and "feature/foo" in remote


def test_cleanup_keeps_checked_out_branch_and_dry_run_changes_nothing(cfg, tmp_path):
    _setup(cfg, tmp_path)
    _merged_branch(cfg, "koi/T-001-x")
    res = gitclean.cleanup(cfg.repo, "origin", "main", set(), cfg.runs_dir, set(), set(), dry_run=True)
    assert res["branches"] == ["koi/T-001-x"] and "koi/T-001-x" in _heads(cfg.repo)
    git("checkout", "-q", "koi/T-001-x", cwd=cfg.repo)
    res = gitclean.cleanup(cfg.repo, "origin", "main", set(), cfg.runs_dir, set(), set())
    assert res["branches"] == [] and "koi/T-001-x" in _heads(cfg.repo)


def test_cleanup_prunes_stale_remote_tracking_refs(cfg, tmp_path):
    bare = _setup(cfg, tmp_path)
    _branch(cfg, "koi/T-009-z", {3: "z"})
    git("push", "-q", "origin", "koi/T-009-z", cwd=cfg.repo)
    git("branch", "-q", "-D", "koi/T-009-z", cwd=cfg.repo)
    git("update-ref", "-d", "refs/heads/koi/T-009-z", cwd=bare)
    assert gitops.ref_exists(cfg.repo, "refs/remotes/origin/koi/T-009-z")
    res = gitclean.cleanup(cfg.repo, "origin", "main", set(), cfg.runs_dir, set(), set())
    assert not res["errors"] and not gitops.ref_exists(cfg.repo, "refs/remotes/origin/koi/T-009-z")


def test_stale_scratch_dirs_removed_but_fresh_active_and_foreign_kept(cfg, tmp_path):
    _setup(cfg, tmp_path, remote=False)
    runs = cfg.runs_dir
    old = time.time() - 3 * 86400
    names = ["integrate-T-001", "merge-T-002", "release", "integrate-T-003", "00001-T-004-programmer", "notes"]
    for n in names:
        (runs / n).mkdir(parents=True)
        (runs / n / "f").write_text("x")
        os.utime(runs / n, (old, old))
    (runs / "integrate-T-005").mkdir()  # fresh
    outside = tmp_path / "integrate-T-006"
    outside.mkdir()
    os.utime(outside, (old, old))
    res = gitclean.cleanup(cfg.repo, "origin", "main", set(), runs, set(), {runs / "integrate-T-003"})
    assert sorted(res["dirs"]) == ["integrate-T-001", "merge-T-002", "release"]
    left = {p.name for p in runs.iterdir()}
    assert left == {"integrate-T-003", "00001-T-004-programmer", "notes", "integrate-T-005"} and outside.exists()


def test_one_failing_step_does_not_stop_the_others(cfg, tmp_path, monkeypatch):
    _setup(cfg, tmp_path)
    _merged_branch(cfg, "koi/T-001-x")
    (cfg.runs_dir / "merge-T-001").mkdir(parents=True)
    old = time.time() - 3 * 86400
    os.utime(cfg.runs_dir / "merge-T-001", (old, old))
    real = gitops.delete_branch

    def boom(*a, **k):
        raise gitops.GitError("nope")
    monkeypatch.setattr(gitops, "delete_branch", boom)
    res = gitclean.cleanup(cfg.repo, "origin", "main", set(), cfg.runs_dir, set(), set())
    monkeypatch.setattr(gitops, "delete_branch", real)
    assert any("delete koi/T-001-x" in e for e in res["errors"])
    assert res["dirs"] == ["merge-T-001"] and not (cfg.runs_dir / "merge-T-001").exists()


def test_engine_git_cleanup_keeps_open_ticket_branch_and_logs_event(cfg, tmp_path):
    _setup(cfg, tmp_path, remote=False)
    e = make_engine(cfg, happy_agent)
    _merged_branch(cfg, "koi/T-001-a")
    _merged_branch(cfg, "koi/T-002-b")
    e.board.create("A", status="done", branch="koi/T-001-a")
    e.board.create("B", status="review", branch="koi/T-002-b")
    res = e.git_cleanup()
    assert res["branches"] == ["koi/T-001-a"]
    assert {"koi/T-002-b"} <= _heads(cfg.repo)
    assert any(ev["kind"] == "git_cleanup" for ev in e.store.events(limit=20))


def test_refresh_inflight_merges_clean_flags_conflict_and_skips_busy(cfg, tmp_path):
    _setup(cfg, tmp_path)
    e = make_engine(cfg, happy_agent)
    _branch(cfg, "koi/clean", {19: "clean"})
    _branch(cfg, "koi/clash", {2: "clash"})
    c = e.board.create("C", status="review", branch="koi/clean")
    k = e.board.create("K", status="review", branch="koi/clash")
    (cfg.repo / "app.txt").write_text((cfg.repo / "app.txt").read_text().replace("line 2\n", "main two\n"))
    git("commit", "-qam", "main moves", cwd=cfg.repo)
    git("push", "-q", "origin", "main", cwd=cfg.repo)
    clash_head = git("rev-parse", "koi/clash", cwd=cfg.repo)
    res = e.refresh_inflight()
    assert res[c.id] == "clean" and res[k.id] == "conflict"
    assert gitops.is_ancestor(cfg.repo, "main", "koi/clean")
    assert git("rev-parse", "koi/clash", cwd=cfg.repo) == clash_head
    assert e.board.get(k.id).meta.get("conflict_with_base") is True


def test_refresh_inflight_respects_integrate_early_off(cfg, tmp_path):
    _setup(cfg, tmp_path, remote=False)
    cfg.git.integrate_early = False
    assert make_engine(cfg, happy_agent).refresh_inflight() == {}
