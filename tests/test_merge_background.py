"""The merge's verify command runs in the background: the loop keeps going, one merge at a time."""

import json
import threading

from conftest import git, settle
from koi.engine import Engine
from koi.store import Store
from test_conflicts import _replace, _scenario, resolving_agent
from test_engine import FixedBudget, happy_agent, make_engine, run_until_quiet
from test_hotfix_lane import _released
from conftest import FakeRunner


def _pending(cfg, tmp_path):
    cfg.git.verify_command = "make test"
    e, t, remote = _scenario(cfg, tmp_path, resolving_agent(), {"app.py": _replace(1, "base\n")},
                             {"app.py": _replace(5, "feature\n")})  # different lines: merges cleanly
    e.runner.command_gate = threading.Event()
    return e, t, remote


def _wait_started(e):
    import time
    for _ in range(400):
        if e.runner.verified:
            return
        time.sleep(0.005)


def test_slow_verify_does_not_block_the_loop_and_merges_later(cfg, tmp_path):
    e, t, remote = _pending(cfg, tmp_path)
    before = git("rev-parse", "main", cwd=remote)
    assert e.merge(t) is False
    _wait_started(e)
    assert e._merges and e.board.get(t.id).status == "ready_to_merge"
    assert "merging: running tests" in e.board.get(t.id).path.read_text()
    assert e.background_state() == [{"kind": "merge", "ticket": t.id, "state": "running tests"}]  # one entry per ticket
    assert e.project_state()[0] == "working"
    cfg.limits.max_background = 1
    other = e.board.create("Second", status="ready_to_merge", branch="koi/none")
    assert e.merge(e.board.get(other.id)) is False  # the limit is reached: waits, not even looked at
    e.tick()  # returns while the verify is still gated
    assert e._merges and git("rev-parse", "main", cwd=remote) == before
    e.runner.command_gate.set()
    settle(e)
    assert e.board.get(t.id).status == "done" and not e._merges
    assert git("rev-parse", "main", cwd=remote) != before
    assert not (cfg.runs_dir / f"merge-{t.id}").exists()


def test_red_verify_bounces_like_before(cfg, tmp_path):
    e, t, remote = _pending(cfg, tmp_path)
    e.runner.verify_result = (1, "2 failed")
    before = git("rev-parse", "main", cwd=remote)
    e.merge(t)
    e.runner.command_gate.set()
    settle(e)
    t = e.board.get(t.id)
    assert t.status != "ready_to_merge" and git("rev-parse", "main", cwd=remote) == before
    assert not e._merges


def test_shutdown_mid_verify_then_fresh_engine_merges_again(cfg, tmp_path):
    e, t, remote = _pending(cfg, tmp_path)
    e.merge(t)
    _wait_started(e)
    ws = cfg.runs_dir / f"merge-{t.id}"
    assert ws.exists()
    e.shutdown()
    assert not e._merges and not ws.exists()
    assert f"merge-{t.id}" in e.runner.stopped_commands
    assert e.board.get(t.id).status == "ready_to_merge"
    e2 = Engine(cfg, runner=FakeRunner(resolving_agent()), budget=FixedBudget(), notifier=lambda *a, **k: None,
                store=Store(cfg.db_path))
    e2.merge(e2.board.get(t.id))
    settle(e2)
    assert e2.board.get(t.id).status == "done"


def test_stale_merge_workspaces_are_removed_at_start(cfg):
    stale = cfg.runs_dir / "merge-T-999"
    stale.mkdir(parents=True)
    (stale / "x").write_text("x")
    make_engine(cfg, happy_agent).clear_stale_workspaces()
    assert not stale.exists()


def test_hotfix_verify_runs_in_the_background(cfg, tmp_path):
    cfg.git.check_command = "off"  # these tests are about the merge-time verify
    remote, e = _released(cfg, tmp_path)
    e.store.set("unreleased_tickets", json.dumps(["T-2"]))
    cfg.git.verify_command = "make test"
    e.runner.command_gate = threading.Event()
    t = e.board.create("Fix crash", hotfix=True)
    for _ in range(40):
        e.tick()
        if e._merges:
            break
    assert e._merges.get(t.id) and e._merges[t.id]["kind"] == "hotfix"
    assert e.board.get(t.id).status == "ready_to_merge"
    assert git("tag", "-l", "v0.1.1", cwd=remote) == ""
    e.runner.command_gate.set()
    settle(e)
    run_until_quiet(e, 10)
    t = e.board.get(t.id)
    assert t.status == "done" and t.meta["released"] == "v0.1.1"
    assert git("cat-file", "-t", "v0.1.1", cwd=remote) == "tag"


def test_three_ready_tickets_prepare_in_parallel_up_to_the_limit_then_land_one_by_one(cfg, tmp_path):
    from test_merge_parked import _clean_ticket
    cfg.limits.max_background = 2
    e, t, remote = _pending(cfg, tmp_path)
    c1, c2 = _clean_ticket(e, cfg, "One"), _clean_ticket(e, cfg, "Two")
    e.sync_remote(force=True)
    _wait_started(e)
    assert len(e._merges) == 2  # limit: the third waits
    assert all(c["ws"].exists() and c["ws"].name == f"merge-{c['ticket']}" for c in e._merges.values())
    assert len({c["ws"] for c in e._merges.values()}) == 2
    cfg.limits.max_background = 3
    e.sync_remote(force=True)
    assert len(e._merges) == 3
    e.runner.command_gate.set()
    for _ in range(6):  # the first to land moves the base: the others prepare again, then land
        settle(e)
    assert [e.board.get(x.id).status for x in (t, c1, c2)] == ["done"] * 3
    assert not e._merges
