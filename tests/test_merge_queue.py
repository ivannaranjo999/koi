"""One queue of merges: their order, one at a time, and the next one starts when the slot is free (T-445)."""
import datetime as dt
import threading
import time

import pytest

from conftest import git, settle
from engine_helpers import happy_agent, make_engine

from koi.merge_queue import sort_key

pytestmark = pytest.mark.usefixtures("manual_release")

LINES = [f"line {i}\n" for i in range(30)]


class Gates:
    """Fake merge tests that end only when the test says so."""

    def __init__(self, engine):
        self.started, self.gates = [], {}
        engine.runner.run_command = self.run

    def _gate(self, tid):
        return self.gates.setdefault(tid, threading.Event())

    def run(self, repo, command, timeout_s, name=None, cpus=None):
        tid = name.removeprefix("merge-")
        self.started.append(tid)
        assert self._gate(tid).wait(30)
        return 0, "ok"

    def end(self, e, tid):
        """Let the merge tests of `tid` finish and run the one tick that applies them."""
        self._gate(tid).set()
        end = time.monotonic() + 10
        while e.background.is_running(f"merge:{tid}"):
            assert time.monotonic() < end
            time.sleep(0.005)
        e.tick()


def _engine(cfg):
    cfg.git.verify_command = "make test"
    cfg.git.auto_merge = True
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


def _ready(e, tid):
    e.board.update(tid, status="ready_to_merge")
    return e.merge(e.board.get(tid))


def _status(e, tid):
    return e.board.get(tid).status


def test_sort_key_bug_then_priority_then_number():
    class T:
        def __init__(self, id, priority=3, kind="feature"):
            self.id, self.priority, self.kind = id, priority, kind
    got = sorted([T("T-10"), T("T-9"), T("T-11", 1), T("T-12", 5, "bug")], key=sort_key)
    assert [t.id for t in got] == ["T-12", "T-11", "T-9", "T-10"]
    assert sort_key(T("T-2", 5), hotfix=True) < sort_key(T("T-1", 1))


def test_held_merges_start_in_queue_order_as_soon_as_the_slot_is_free(cfg):
    e, gates = _engine(cfg)
    first, low, bug = _ticket(e), _ticket(e, "shared.py", 1, priority=3), _ticket(e, "shared.py", 25, kind="bug")
    assert not _ready(e, first) and first in e._merges
    assert not _ready(e, low) and not _ready(e, bug)
    e.tick()
    assert gates.started == [first] and e._lane_held == {low, bug}
    for ends, starts in ((first, bug), (bug, low)):
        e._last_remote_sync = dt.datetime.now(dt.timezone.utc)  # only the free slot can start the next one
        gates.end(e, ends)
        assert _status(e, ends) == "done" and list(e._merges) == [starts]
    gates.end(e, low)
    settle(e)
    assert _status(e, low) == "done" and gates.started == [first, bug, low]


def test_nothing_is_held_after_a_restart(cfg):
    e, gates = _engine(cfg)
    running, held = _ticket(e), _ticket(e)
    _ready(e, running)
    _ready(e, held)
    assert e._lane_held == {held}
    gates._gate(running).set()
    settle(e)
    e.shutdown()
    again = make_engine(cfg, happy_agent)
    for _ in range(4):
        again.tick()
        settle(again)
    assert _status(again, held) == "done" and _status(again, running) == "done"
