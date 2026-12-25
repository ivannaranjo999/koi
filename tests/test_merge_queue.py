"""One queue for full checks and merges: order, and no work lands that would spoil a running check (T-445)."""
import datetime as dt
import json
import threading
import time

import pytest

from conftest import git, settle
from engine_helpers import happy_agent, make_engine

from koi.merge_queue import sort_key

pytestmark = pytest.mark.usefixtures("manual_release")

LINES = [f"line {i}\n" for i in range(30)]


class Gates:
    """Fake full checks that end only when the test says so."""

    def __init__(self, engine):
        self.started, self.verifies, self.gates, self.results = [], [], {}, {}
        self.hold_merges = set()  # ids whose merge verify also ends only when the test says so
        engine.runner.run_command = self.run

    def _gate(self, tid):
        return self.gates.setdefault(tid, threading.Event())

    def run(self, repo, command, timeout_s, name=None, cpus=None):
        if not (name or "").startswith("check-"):
            self.verifies.append(command)  # a merge verify: koi tested the work a second time
            if (tid := (name or "").removeprefix("merge-")) not in self.hold_merges:
                return 0, "ok"
            assert self._gate(f"merge-{tid}").wait(30)
            return self.results.get(f"merge-{tid}", (0, "ok"))
        tid = name.removeprefix("check-")
        self.started.append(tid)
        assert self._gate(tid).wait(30)
        return self.results.get(tid, (0, "ok"))

    def end(self, e, tid, result=(0, "ok")):
        """Let the check of `tid` (or "merge-<id>": its merge verify) finish and run the one tick that applies it."""
        self.results[tid] = result
        self._gate(tid).set()
        job = f"merge:{tid.removeprefix('merge-')}" if tid.startswith("merge-") else f"check:{tid}"
        end = time.monotonic() + 10
        while e.background.is_running(job):
            assert time.monotonic() < end
            time.sleep(0.005)
        e.tick()


def _engine(cfg, max_checks=2):
    cfg.git.verify_command = "make test"
    cfg.git.auto_merge = True
    cfg.limits.max_checks = max_checks
    (cfg.repo / "shared.py").write_text("".join(LINES))
    git("add", ".", cwd=cfg.repo)
    git("commit", "-q", "-m", "shared", cwd=cfg.repo)
    e = make_engine(cfg, happy_agent)
    e.ensure_work_branch()
    return e, Gates(e)


def _ticket(e, file="own", line=0, **meta):
    """A ticket with a branch that changes `file` (a line of shared.py, or a file of its own)."""
    t = e.board.create("Job", **meta)
    repo, branch = e.cfg.repo, f"koi/{t.id}"
    back = git("rev-parse", "--abbrev-ref", "HEAD", cwd=repo)
    git("checkout", "-q", "-b", branch, e.cfg.git.work_branch, cwd=repo)
    if file == "shared.py":
        lines = list(LINES)
        lines[line] = f"changed by {t.id}\n"
        (repo / file).write_text("".join(lines))
    else:
        (repo / f"{t.id}.py").write_text("x = 1\n")
    git("add", ".", cwd=repo)
    git("commit", "-q", "-m", f"{t.id}: change", cwd=repo)
    git("checkout", "-q", back, cwd=repo)
    e.board.update(t.id, status="needs_human", branch=branch)  # parked until the test moves it: no agent runs
    return t.id


def _check(e, tid):
    e.board.update(tid, status="testing")
    assert e._start_check(e.board.get(tid))


def _ready(e, tid):
    e.board.update(tid, status="ready_to_merge")
    return e.merge(e.board.get(tid))


def _wait(e, gates, n):
    end = time.monotonic() + 10
    while len(gates.started) < n:  # ticking applies the branch refresh a waiting check may be behind
        assert time.monotonic() < end, gates.started
        e.tick()
        time.sleep(0.02)


def _until(e, tid, status):
    """Tick until `tid` has `status`; `settle` would wait for the checks the test still holds open."""
    end = time.monotonic() + 10
    while _status(e, tid) != status:
        assert time.monotonic() < end, _status(e, tid)
        e.tick()
        time.sleep(0.02)


def _status(e, tid):
    return e.board.get(tid).status


def test_sort_key_bug_then_priority_then_number():
    class T:
        def __init__(self, id, priority=3, kind="feature"):
            self.id, self.priority, self.kind = id, priority, kind
    got = sorted([T("T-10"), T("T-9"), T("T-11", 1), T("T-12", 5, "bug")], key=sort_key)
    assert [t.id for t in got] == ["T-12", "T-11", "T-9", "T-10"]
    assert sort_key(T("T-2", 5), hotfix=True) < sort_key(T("T-1", 1))


def test_waiting_checks_start_in_queue_order(cfg):
    e, gates = _engine(cfg, max_checks=1)
    e._runner_gate_closed = lambda: True
    low, high, bug = (_ticket(e, priority=3), _ticket(e, priority=1), _ticket(e, priority=4, kind="bug"))
    for tid in (low, high, bug):
        _check(e, tid)
    e._runner_gate_closed = lambda: False
    e.resume_checks()
    for n, tid in enumerate((bug, high, low), 1):
        _wait(e, gates, n)
        assert gates.started[-1] == tid
        gates.end(e, tid)
    settle(e)


def test_separate_files_check_side_by_side_once_each(cfg):
    e, gates = _engine(cfg)
    a, b = _ticket(e), _ticket(e)
    _check(e, a)
    _check(e, b)
    _wait(e, gates, 2)
    gates.end(e, a)
    gates.end(e, b)
    for _ in range(3):
        e.tick()
        settle(e)
    assert _status(e, a) == _status(e, b) == "done"
    assert sorted(gates.started) == sorted([a, b]) and not gates.verifies


def test_same_file_second_check_waits_for_the_first_to_land(cfg):
    e, gates = _engine(cfg)
    a, b = _ticket(e, "shared.py", 1), _ticket(e, "shared.py", 25)
    _check(e, a)
    _check(e, b)
    _wait(e, gates, 1)
    e.tick()
    assert gates.started == [a] and e._checks == {a}
    gates.end(e, a)
    _until(e, a, "done")
    _wait(e, gates, 2)
    gates.end(e, b)
    settle(e)
    assert _status(e, b) == "done" and gates.started == [a, b] and not gates.verifies


def test_overlapping_merge_is_held_and_lands_when_the_check_ends(cfg):
    e, gates = _engine(cfg)
    running, held, free = _ticket(e, "shared.py", 1), _ticket(e, "shared.py", 25), _ticket(e)
    later = _ticket(e, "shared.py", 12)
    _check(e, running)
    _wait(e, gates, 1)
    assert not _ready(e, held) and _status(e, held) == "ready_to_merge"
    _ready(e, free)
    _until(e, free, "done")  # other files: merges at once
    e.save_queue_snapshot()
    snap = json.loads(e.store.get("queue"))
    assert f"waits for the full check of {running}: both change the same files" in json.dumps(snap)
    assert snap["unexplained"] == []
    _check(e, later)  # a held merge is not starved
    assert e._checks == {running}
    e._last_remote_sync = dt.datetime.now(dt.timezone.utc)
    gates.end(e, running)
    settle(e)
    assert _status(e, held) == "done"  # in the tick the check ended
    _until(e, running, "done")


def test_failing_head_returns_and_the_next_check_starts(cfg):
    e, gates = _engine(cfg)
    a, b = _ticket(e, "shared.py", 1), _ticket(e, "shared.py", 25)
    _check(e, a)
    _check(e, b)
    _wait(e, gates, 1)
    gates.end(e, a, (1, "FAILED"))
    _wait(e, gates, 2)
    assert gates.started == [a, b] and _status(e, a) != "ready_to_merge"
    gates.end(e, b)
    settle(e)


def test_timed_out_check_releases_the_held_merge(cfg):
    e, gates = _engine(cfg)
    running, held = _ticket(e, "shared.py", 1), _ticket(e, "shared.py", 25)
    _check(e, running)
    _wait(e, gates, 1)
    assert not _ready(e, held)
    gates.end(e, running, (124, "timeout"))
    settle(e)
    assert _status(e, held) == "done" and not e._lane_held


def test_held_merge_that_can_no_longer_merge_holds_no_check(cfg):
    e, gates = _engine(cfg)
    running, held, later = (_ticket(e, "shared.py", n) for n in (1, 25, 12))
    _check(e, running)
    _wait(e, gates, 1)
    assert not _ready(e, held)
    e.board.update(held, status="needs_human")
    assert e._check_blocked_by(e.board.get(later)) == [running]
    assert not e._lane_held
    gates.end(e, running)
    settle(e)


def test_parked_merge_blocks_no_check_and_a_hotfix_is_never_held(cfg):
    cfg.git.work_branch = "koi/dev"  # the hotfix lane needs a separate work branch
    e, gates = _engine(cfg)
    parked, b = _ticket(e, "shared.py", 1), _ticket(e, "shared.py", 25)
    e.board.update(parked, status="ready_to_merge")
    e._parked_merge[parked] = {"why": "conflict"}
    e._lane_held.add(parked)
    assert e._check_blocked_by(e.board.get(b)) == []
    _check(e, b)
    _wait(e, gates, 1)
    hot = _ticket(e, "shared.py", 12, hotfix=True)
    assert e._hotfix_lane(e.board.get(hot))
    assert e._merge_blocked_by([e.board.get(hot)]) == []
    assert e._check_blocked_by(e.board.get(hot)) == []
    gates.end(e, b)
    settle(e)


def test_nothing_is_held_after_a_restart(cfg):
    e, gates = _engine(cfg)
    running, held = _ticket(e, "shared.py", 1), _ticket(e, "shared.py", 25)
    _check(e, running)
    _wait(e, gates, 1)
    assert not _ready(e, held)
    gates.gates[running].set()
    e.shutdown()
    again = make_engine(cfg, happy_agent)
    for _ in range(4):
        again.tick()
        settle(again)
    assert _status(again, held) == "done" and _status(again, running) == "done"


def test_merge_without_a_free_slot_still_lands_before_an_overlapping_check(cfg):
    e, gates = _engine(cfg)
    e._merge_slot_free = lambda: not e._merges  # limits.max_background: 1 for merges
    other, a, b = _ticket(e), _ticket(e, "shared.py", 1), _ticket(e, "shared.py", 25)
    gates.hold_merges.add(other)
    assert not _ready(e, other) and other in e._merges
    _check(e, a)
    _check(e, b)
    _wait(e, gates, 1)
    gates.end(e, a)
    e.tick()
    assert _status(e, a) == "ready_to_merge" and gates.started == [a] and not e._checks
    e._last_remote_sync = dt.datetime.now(dt.timezone.utc)
    gates.end(e, f"merge-{other}")
    assert _status(e, a) == "done"  # retried in the tick the slot freed
    _wait(e, gates, 2)
    gates.end(e, b)
    settle(e)
    assert _status(e, b) == "done" and gates.started == [a, b]


def _check_reason(e, tid):
    snap = json.loads(e.store.get("queue"))
    return next(r for g in snap["waiting"] for x in g["entries"] if x["id"] == tid for r in x["reasons"])


def test_queue_names_the_check_that_holds_an_overlapping_check(cfg):
    """T-410: a check slot is free, so the reason is the other check of the same files."""
    e, gates = _engine(cfg, max_checks=2)
    a, b = _ticket(e, "shared.py", 1), _ticket(e, "shared.py", 25)
    _check(e, a)
    _wait(e, gates, 1)
    _check(e, b)
    e.tick()
    r = _check_reason(e, b)
    assert r["code"] == "check_lane" and r["data"]["waits_for"] == [a]
    assert r["text"] == f"its full check waits for {a}: both change the same files"
    for tid in (a, b):
        gates._gate(tid).set()
    settle(e)


def test_queue_names_the_merge_that_holds_an_overlapping_check(cfg):
    e, gates = _engine(cfg)
    a, b = _ticket(e, "shared.py", 1), _ticket(e, "shared.py", 25)
    gates.hold_merges.add(a)
    assert not _ready(e, a) and a in e._merges
    _check(e, b)
    e.tick()
    r = _check_reason(e, b)
    assert r["code"] == "check_lane" and r["data"]["waits_for"] == [a]
    gates._gate(b).set()
    gates.end(e, f"merge-{a}")
    settle(e)


def test_failing_merge_releases_the_overlapping_check(cfg):
    e, gates = _engine(cfg)
    a, b = _ticket(e, "shared.py", 1), _ticket(e, "shared.py", 25)
    gates.hold_merges.add(a)
    assert not _ready(e, a) and a in e._merges
    _check(e, b)
    e.tick()
    assert not gates.started and not e._checks
    gates.end(e, f"merge-{a}", (1, "FAILED"))
    assert _status(e, a) != "ready_to_merge"
    _wait(e, gates, 1)
    assert gates.started[0] == b
    for tid in (a, b):
        gates._gate(tid).set()
    settle(e)
