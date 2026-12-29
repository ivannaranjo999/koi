"""T-214: conflict rule commands and the in-flight branch refresh run in the background."""

import json
import threading
import time

from conftest import git, settle
from test_conflicts import _scenario, resolving_agent
from test_engine import happy_agent, make_engine
from test_integrate_early import _branch, _setup

from koi import gitcore


def _rules_scenario(cfg, tmp_path):
    start = {"app.py": "x\n", "web/package-lock.json": '{"v": 0}\n'}
    e, t, remote = _scenario(cfg, tmp_path, resolving_agent(), {"web/package-lock.json": '{"v": "base"}\n'},
                             {"web/package-lock.json": '{"v": "feature"}\n'}, start=start)
    e.runner.command_gate = threading.Event()
    return e, t, remote


def _wait(cond, n=400):
    for _ in range(n):
        if cond():
            return True
        time.sleep(0.005)
    return False


def test_slow_rule_command_does_not_block_the_loop_and_merge_finishes_later(cfg, tmp_path):
    e, t, remote = _rules_scenario(cfg, tmp_path)
    before = git("rev-parse", "main", cwd=remote)
    assert e.merge(t) is False
    assert _wait(lambda: e.runner.verified)
    assert e._merges.get(t.id) and e._merges[t.id]["kind"] == "rules"
    assert "merging: resolving conflicts" in e.board.get(t.id).path.read_text()
    assert e.background_state()[0]["state"] == "resolving conflicts"
    assert e.project_state()[0] == "working"
    other = e.board.create("Second", status="ready_to_merge", branch="koi/none")
    assert e.merge(e.board.get(other.id)) is False  # still one merge at a time
    e.tick()  # returns while the rule command is gated
    assert e._merges and git("rev-parse", "main", cwd=remote) == before
    assert not e.store.active_runs()  # no AI slot
    e.runner.command_gate.set()
    settle(e)
    assert not e._merges and e.board.get(t.id).status == "done"
    assert git("rev-parse", "main", cwd=remote) != before
    assert "resolver" not in [r for r, _ in e.runner.started]  # the rule solved it; tick() also started new agents


def test_rules_that_do_not_resolve_fall_back_to_the_resolver(cfg, tmp_path):
    e, t, remote = _rules_scenario(cfg, tmp_path)
    e.runner.command_gate.set()
    e.runner.verify_result = (1, "npm failed")  # the rule fails: conflict remains
    assert e.merge(t) is False
    settle(e)
    assert [r for r, _ in e.runner.started] == ["resolver"]
    assert not e._merges


def test_shutdown_mid_rules_leaves_no_workspace(cfg, tmp_path):
    e, t, remote = _rules_scenario(cfg, tmp_path)
    assert e.merge(t) is False
    assert _wait(lambda: e.runner.verified)
    assert (cfg.runs_dir / f"merge-{t.id}").exists()
    e.shutdown()
    assert not e._merges and not (cfg.runs_dir / f"merge-{t.id}").exists()
    assert e.board.get(t.id).status == "ready_to_merge"


def _refresh_setup(cfg, tmp_path):
    _setup(cfg, tmp_path)
    e = make_engine(cfg, happy_agent)
    _branch(cfg, "koi/clean", {19: "clean"})
    _branch(cfg, "koi/clash", {2: "clash"})
    c = e.board.create("C", status="review", branch="koi/clean")
    k = e.board.create("K", status="review", branch="koi/clash")
    (cfg.repo / "app.txt").write_text((cfg.repo / "app.txt").read_text().replace("line 2\n", "main two\n"))
    git("commit", "-qam", "main moves", cwd=cfg.repo)
    git("push", "-q", "origin", "main", cwd=cfg.repo)
    return e, c, k


def test_refresh_runs_in_the_background_and_applies_in_poll(cfg, tmp_path):
    e, c, k = _refresh_setup(cfg, tmp_path)
    gate = threading.Event()
    real = e._integrate_git
    e._integrate_git = lambda *a: (gate.wait(10), real(*a))[1]
    clean_head = git("rev-parse", "koi/clean", cwd=cfg.repo)
    res = e.integrate_early(wait=False)
    assert res == {c.id: "queued", k.id: "queued"}
    assert e.integrate_early(wait=False) == {c.id: "queued", k.id: "queued"}  # one refresh per ticket
    assert git("rev-parse", "koi/clean", cwd=cfg.repo) == clean_head  # nothing happened yet
    assert not e.store.active_runs()
    gate.set()
    settle(e)
    assert gitcore.is_ancestor(cfg.repo, "main", "koi/clean")
    assert e.board.get(k.id).meta.get("conflict_with_base") is True
    assert "branch updated" in e.board.get(c.id).path.read_text()
    assert e._refreshing == {} and not list(cfg.runs_dir.glob("integrate-*"))


def test_refresh_respects_max_background_and_queues(cfg, tmp_path):
    cfg.limits.max_background = 1
    e, c, k = _refresh_setup(cfg, tmp_path)
    e.background = type(e.background)(1)
    gate = threading.Event()
    real = e._integrate_git
    e._integrate_git = lambda *a: (gate.wait(10), real(*a))[1]
    e.integrate_early(wait=False)
    assert len(e.background.running()) == 2 and sum(j["state"] == "running" for j in e.background.running()) == 1
    gate.set()
    for _ in range(50):
        settle(e)
        if not e._refreshing:
            break
    assert gitcore.is_ancestor(cfg.repo, "main", "koi/clean") and e.board.get(k.id).meta.get("conflict_with_base")


def test_first_tick_after_start_refreshes_without_waiting(cfg, tmp_path):
    e, c, k = _refresh_setup(cfg, tmp_path)
    gate = threading.Event()
    real = e._integrate_git
    e._integrate_git = lambda *a: (gate.wait(10), real(*a))[1]
    e.sync_remote(force=True)  # returns although the refresh is gated
    assert set(e._refreshing) == {c.id, k.id}
    gate.set()
    settle(e)
    assert gitcore.is_ancestor(cfg.repo, "main", "koi/clean")


def test_shutdown_mid_refresh_and_stale_dirs_removed_at_start(cfg, tmp_path):
    e, c, k = _refresh_setup(cfg, tmp_path)
    gate = threading.Event()
    e._integrate_git = lambda *a: gate.wait(10)
    e.integrate_early(wait=False)
    e.shutdown()
    assert e._refreshing == {}
    gate.set()
    (cfg.runs_dir / "integrate-T-9").mkdir(parents=True)
    make_engine(cfg, happy_agent).clear_stale_workspaces()
    assert not (cfg.runs_dir / "integrate-T-9").exists()
