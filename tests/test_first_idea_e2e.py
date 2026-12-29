"""A new project with the default setup takes a small idea to merged, with the real `koi up` loop and a fake Claude CLI;
and what older versions of koi left behind (removed roles) still shows."""

import os
import re
import shutil
import signal
import subprocess
import time

import pytest

from koi import config as config_mod
from koi.board import Board
from koi.store import Store

from first_run_helpers import Newcomer

pytestmark = pytest.mark.skipif(not all(map(shutil.which, ("sh", "bash", "git"))), reason="needs sh, bash and git")

REMOVED = ("planner", "programmer", "tester", "security")


def _up_until_done(me, ticket_id, timeout=90.0):
    """`koi up` as a process of its own, watched only through `koi get tickets`, stopped like Ctrl-C."""
    up = subprocess.Popen(["koi", "up"], cwd=me.repo, env={**me.env, "PYTHONUNBUFFERED": "1"}, text=True,
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          start_new_session=True)
    end = time.monotonic() + timeout
    try:
        while ticket_id not in me.koi("get", "tickets", "-s", "done"):
            assert up.poll() is None and time.monotonic() < end, me.koi("logs", "--events")
            time.sleep(1)
    finally:
        if up.poll() is None:
            os.kill(up.pid, signal.SIGINT)
        try:
            log = up.communicate(timeout=30)[0]
        except subprocess.TimeoutExpired:
            os.killpg(up.pid, signal.SIGKILL)
            raise
    return log


def test_a_small_idea_is_built_reviewed_and_merged(tmp_path, monkeypatch):
    me = Newcomer(tmp_path, "claude")
    me.install("claude")
    me.koi("init", "--yes", "--tool", "claude", "--runner", "local", "--auto-merge")
    me.log_in("claude")
    assert "default" in me.koi("workflow", "show")
    ticket_id = re.search(r"T-\d+", me.koi("idea", "Print a greeting"))[0]

    log = _up_until_done(me, ticket_id)

    assert ticket_id in log
    me.git("fetch", "-q")
    monkeypatch.setenv("HOME", str(me.home))
    cfg = config_mod.load("habits")
    assert me.git("show", f"origin/{cfg.git.work_branch}:feature.py") == "print('hi')"
    assert [r["role"] for r in reversed(Store(cfg.db_path).runs(ticket_id))] == ["builder", "reviewer"]


def test_history_of_removed_roles_still_shows(tmp_path, monkeypatch):
    me = Newcomer(tmp_path, "claude")
    me.install("claude")
    me.koi("init", "--yes", "--tool", "claude", "--runner", "local", "--auto-merge")
    monkeypatch.setenv("HOME", str(me.home))
    cfg = config_mod.load("habits")
    board, store = Board(cfg.board_dir), Store(cfg.db_path)
    old = board.create("Old ticket", status="done", role="tester", pipeline="strict").id
    for role in REMOVED:
        run = store.add_run(old, role, "sonnet", complexity="small", risk="normal")
        store.update_run(run, status="finished", outcome="success", cost_usd=1.25, num_turns=3)
        store.set_quality(run, 1)
        board.add_handoff(old, role, f"# {old} · {role}\nold {role} work\n")

    shown = me.koi("describe", old)
    listed, cost, models = me.koi("get", "runs"), me.koi("get", "cost"), me.koi("get", "models", "-a")
    assert "Old ticket" in me.koi("get", old)
    for role in REMOVED:
        assert role in shown and role in listed and role in cost and role in models, role
