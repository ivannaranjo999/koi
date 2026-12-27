"""T-146: zero-AI refresh of in-flight branches. The cleanup of finished ones is in test_finished_branches.py."""

from conftest import git
from test_engine import happy_agent, make_engine
from test_integrate_early import _branch, _setup

from koi import gitops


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
