"""A merge in a small-changes project is held up only by failures the ticket adds (T-637)."""

import json

import pytest

from conftest import git, settle
from engine_helpers import happy_agent, make_engine
from test_conflicts import _commit
from test_merge_queue import _ticket

from koi import old_failures
from koi.old_failures import Outcome
from koi.runners import OUTPUT_TAIL

pytestmark = pytest.mark.usefixtures("manual_release")

A, B, C = "tests/test_a.py::test_a", "tests/test_b.py::test_b", "tests/test_c.py::test_c"


def pytest_output(names):
    return "".join(f"FAILED {n} - assert 0\n" for n in names) + f"{len(names)} failed, 9 passed in 3.10s\n"


def go_output(names):
    return "".join(f"--- FAIL: {n} (0.00s)\n" for n in names) + "FAIL\nFAIL\tshop/cart\t0.002s\n"


class FakeTests:
    """Fake test runs: what fails follows from the files in the checkout (`fails`: file -> names, None = always)."""

    def __init__(self, e, fails, output=pytest_output):
        self.e, self.fails, self.output, self.runs, self.special = e, fails, output, [], {}
        e.runner.run_command = self.run

    def run(self, ws, command, timeout_s, name=None, cpus=None, **kept):
        code, text = self.result(ws, command, kept)
        return code, text[-kept.get("keep", OUTPUT_TAIL):]  # cut like the real runners

    def result(self, ws, command, kept):
        where = "base" if ws.name.endswith("-base") else "merge"
        self.runs.append((where, command))
        self.kept = kept
        if where in self.special:
            return self.special[where]
        files = {p.name for p in ws.glob("*.py")}
        bad = [n for f, names in self.fails.items() if f is None or f in files for n in names]
        bad = [n for n in bad if f"fix-{n[-1]}.py" not in files]
        if "::" in command:
            bad = [n for n in bad if n in command]
        return (1, self.output(bad)) if bad else (0, "9 passed in 1.00s")

    def count(self, where):
        return sum(w == where for w, _ in self.runs)


def engine(cfg, command="pytest -q"):
    cfg.commands.verify = command
    cfg.code.small_changes = True
    cfg.git.auto_merge = True
    e = make_engine(cfg, happy_agent)
    e.ensure_work_branch()
    return e


def merge(e, *tids):
    for tid in tids:
        e.board.update(tid, status="ready_to_merge")
    e.merge(e.board.get(tids[-1]))
    for _ in range(6):
        settle(e)


def adds(e, tid, name):
    """The ticket's branch gets one more file."""
    back = git("rev-parse", "--abbrev-ref", "HEAD", cwd=e.cfg.repo)
    git("checkout", "-q", f"koi/{tid}", cwd=e.cfg.repo)
    _commit(e.cfg.repo, {name: "x = 1\n"}, "more")
    git("checkout", "-q", back, cwd=e.cfg.repo)


def status(e, tid):
    return e.board.get(tid).status


def record(e):
    return json.loads(e.store.get("old_failures:" + e.cfg.git.work_branch))


def notices(e):
    return "\n".join(r["message"] for r in e.store.events(1000, kinds=["notice"]))


TOOLS = pytest.mark.parametrize("command, output, a, b", [
    ("pytest -q", pytest_output, A, B), ("go test ./...", go_output, "TestA", "TestB")])


@TOOLS
def test_only_old_failures_land(cfg, command, output, a, b):
    e = engine(cfg, command)
    tests, tid = FakeTests(e, {None: [a, b]}, output), _ticket(e)
    merge(e, tid)
    assert status(e, tid) == "done" and [w for w, _ in tests.runs] == ["merge", "base"]
    text = f"2 tests that already failed on {cfg.git.work_branch} still fail"
    assert text in e.board.get(tid).path.read_text() and text in notices(e)
    assert record(e)["sha"] == git("rev-parse", cfg.git.work_branch, cwd=cfg.repo)
    assert tests.kept == {"keep": old_failures.OUTPUT_KEPT}
    assert not list(cfg.runs_dir.glob("merge-*"))


@TOOLS
def test_a_new_failure_goes_back_and_only_that_one_is_work(cfg, command, output, a, b):
    e = engine(cfg, command)
    tid = _ticket(e)
    tests = FakeTests(e, {None: [a], f"{tid}.py": [b]}, output)
    merge(e, tid)
    t = e.board.get(tid)
    assert t.status == "in_progress" and t.meta["bounces"] == 1
    log = next(line for line in t.path.read_text().splitlines() if "1 new test failure in" in line)
    assert b in log and a not in log
    handoff = "\n".join(str(p.read_text()) for p in e.board.handoffs(tid))
    new, old = handoff.split("New failures, to be fixed:")[1].split("```")[0].split("Already failing on")
    assert b in new and a not in new and a in old and b not in old and "do not fix them" in old
    reruns = [c for _, c in tests.runs if c == f"pytest -q {B}"]
    assert len(reruns) == (command == "pytest -q")  # the old failure does not run again


def test_a_new_failure_far_above_the_end_of_the_output_is_seen(cfg):
    e = engine(cfg)
    tid = _ticket(e)
    FakeTests(e, {None: [A], f"{tid}.py": [B]},
              lambda bad: "".join(f"FAILED {n} - assert 0\n" + "x" * OUTPUT_TAIL + "\n" for n in reversed(bad))
              + pytest_output([n for n in bad if n == A]))
    merge(e, tid)
    assert status(e, tid) == "in_progress"


def test_an_unreliable_new_failure_does_not_hold_the_merge(cfg):
    e = engine(cfg)
    tid = _ticket(e)
    tests = FakeTests(e, {None: [A], f"{tid}.py": [B]})
    real = tests.run
    e.runner.run_command = lambda ws, command, *a, **k: (0, "1 passed") if B in command else real(ws, command, *a, **k)
    merge(e, tid)
    assert status(e, tid) == "done" and record(e)["ids"] == [A]
    assert "unreliable test" in e.board.get(tid).path.read_text()


def test_a_fixed_failure_leaves_the_record_and_is_new_when_it_comes_back(cfg):
    e = engine(cfg)
    fixes, breaks = _ticket(e), _ticket(e)
    adds(e, fixes, "fix-a.py")
    tests = FakeTests(e, {None: [A, B]})
    merge(e, fixes)
    assert status(e, fixes) == "done" and record(e)["ids"] == [B]
    tests.fails = {None: [B], f"{breaks}.py": [C[:-1] + "x"]}
    merge(e, breaks)
    assert status(e, breaks) == "in_progress" and record(e)["ids"] == [B]
    assert tests.count("base") == 1


def test_the_target_branch_is_tested_once_until_somebody_else_pushes(cfg):
    e = engine(cfg)
    tests, tids = FakeTests(e, {None: [A]}), [_ticket(e) for _ in range(4)]
    merge(e, tids[0])
    merge(e, tids[1])
    e.shutdown()
    e = make_engine(cfg, happy_agent)  # a restart keeps the record
    e.runner.run_command = tests.run
    merge(e, tids[2])
    assert [status(e, t) for t in tids[:3]] == ["done"] * 3 and tests.count("base") == 1
    git("checkout", "-q", cfg.git.work_branch, cwd=cfg.repo)
    _commit(cfg.repo, {"foreign.py": "y = 2\n"}, "somebody else")
    merge(e, tids[3])
    assert status(e, tids[3]) == "done" and tests.count("base") == 2


def test_a_restart_while_the_target_branch_is_tested_starts_the_merge_over(cfg):
    e = engine(cfg)
    tests, tid = FakeTests(e, {None: [A]}), _ticket(e)
    e.board.update(tid, status="ready_to_merge")
    e.merge(e.board.get(tid))
    settle(e)
    assert "merged" in e._merges[tid]
    e.shutdown()
    e = make_engine(cfg, happy_agent)
    e.runner.run_command = tests.run
    merge(e, tid)
    assert status(e, tid) == "done"


def test_a_failing_related_test_does_not_hide_the_rest_of_the_suite(cfg):
    e = engine(cfg)
    tid = _ticket(e)
    adds(e, tid, "test_own.py")
    tests = FakeTests(e, {None: [A]})
    merge(e, tid)
    merges = [c for w, c in tests.runs if w == "merge"]
    assert len(merges) == 2 and "test_own.py" in merges[0] and "test_own.py" not in merges[1]
    assert status(e, tid) == "done"
    other = _ticket(e)
    adds(e, other, "test_other.py")
    merge(e, other)
    assert status(e, other) == "done" and tests.runs[-1] == ("merge", merges[1])  # known: the whole suite at once


@pytest.mark.parametrize("new", [False, True])
def test_a_ship_group(cfg, new):
    e = engine(cfg)
    a = _ticket(e)
    b = _ticket(e, ships_with=[a])
    tests = FakeTests(e, {None: [A], f"{a}.py": [B] if new else []})
    merge(e, a, b)
    assert tests.count("base") == 1
    if not new:
        assert [status(e, t) for t in (a, b)] == ["done", "done"]
        assert "merged together" in notices(e) and "1 test that already failed" in notices(e)
        return
    assert status(e, b) == "in_progress"
    for t in (a, b):
        assert f"to be fixed:\n- `{B}`\n" in "\n".join(p.read_text() for p in e.board.handoffs(t))


@pytest.mark.parametrize("special, why", [
    ({"base": (124, "timed out")}, "its tests timed out after"),
    ({"base": (127, "make: not found")}, "could not run (exit code 127)"),
    ({"base": (2, "error: it is broken")}, "fail without naming a test"),
    ({"merge": (1, "")}, "names no failure"),
    ({"merge": (3, pytest_output([A]))}, "exit code 3 instead of 1"),
    ({"merge": (1, pytest_output([A]) + "x" * old_failures.OUTPUT_KEPT)}, "too much"),
])
def test_a_person_decides_when_koi_cannot_tell(cfg, special, why):
    e = engine(cfg)
    tid, before = _ticket(e), git("rev-parse", cfg.git.work_branch, cwd=cfg.repo)
    FakeTests(e, {None: [A]}).special = special
    merge(e, tid)
    t = e.board.get(tid)
    assert t.status == "needs_human" and why in t.path.read_text() and not t.meta.get("bounces")
    assert git("rev-parse", cfg.git.work_branch, cwd=cfg.repo) == before


def test_docker_trouble_on_the_target_branch_waits(cfg, monkeypatch):
    e = engine(cfg)
    tid = _ticket(e)
    FakeTests(e, {None: [A]}).special = {"base": (125, "docker: broken")}
    monkeypatch.setattr(e, "_infra_command", lambda code, output, tid=None: code == 125)
    e.board.update(tid, status="ready_to_merge")
    e.merge(e.board.get(tid))
    settle(e)
    settle(e)
    assert status(e, tid) == "ready_to_merge" and not e._merges and e.store.get("old_failures:main") is None


def test_a_green_target_branch_changes_nothing(cfg):
    e = engine(cfg)
    tid = _ticket(e)
    tests = FakeTests(e, {f"{tid}.py": [B]})
    merge(e, tid)
    assert status(e, tid) == "in_progress" and tests.runs[-1] == ("merge", f"pytest -q {B}")
    assert "`pytest -q` failed on the merged code" in e.board.get(tid).path.read_text()


@TOOLS
def test_a_normal_project_never_tests_the_target_branch(cfg, command, output, a, b):
    e = engine(cfg, command)
    cfg.code.small_changes = False
    tests, tid = FakeTests(e, {None: [a]}, output), _ticket(e)
    merge(e, tid)
    assert status(e, tid) == "in_progress" and tests.count("base") == 0 and tests.kept == {}
    assert len(tests.runs) == (2 if command == "pytest -q" else 1)
    assert not e.store.get("old_failures:" + cfg.git.work_branch)
    assert f"`{command}` failed on the merged code" in e.board.get(tid).path.read_text()


# ------------------------------------------------------------------ compare
def out(*ids, code=1, lines=None, total=0, **more):
    return Outcome(code, list(ids), lines if lines is not None else {"boom": 1}, total, **more)


@pytest.mark.parametrize("base, merged, new, old, unknown", [
    (out("a", "b"), out("a"), (), ("a",), ""),
    (out("a"), out("a", "b"), ("b",), ("a",), ""),
    (out("a"), out("a", stopped=True), (), (), "stopped before"),
    (out("a", stopped=True), out("a", stopped=True), (), ("a",), ""),
    (out("a", stopped=True), out("b"), (), (), "stopped early"),
    (out("a", cut=True), out("a"), (), (), "too much"),
    (out(), out(), (), ("boom",), ""),
    (out(), out(lines={"boom": 1, "bang": 1}), ("bang",), ("boom",), ""),
    (out(), out(lines={"boom": 2}), (), (), "more failures"),
    (out(total=2), out(total=3), (), (), "more failures"),
    (out("a"), out(), (), (), "no longer names"),
])
def test_compare(base, merged, new, old, unknown):
    v = old_failures.compare(base, merged)
    assert (v.new, v.old) == (new, old) and unknown in v.unknown and bool(v.unknown) == bool(unknown)
    assert v.only_old == (not new and not unknown)


def test_tests_that_never_ran_do_not_land_because_the_new_failure_was_unreliable():
    v = old_failures.compare(out("a"), out("a", "b", stopped=True))
    assert v.new == ("b",) and not v.unknown
    assert "stopped before" in v.rerun(True, []).unknown and not v.rerun(False, ["b"]).unknown


def test_without_test_names_the_handoff_lists_only_the_new_lines():
    text = old_failures.work(old_failures.compare(out(), out(lines={"boom": 1, "bang": 1})), "dev")
    assert "- `bang`" in text and "boom" not in text and "on dev too" in text


def test_the_message_says_that_an_early_stop_may_hide_failures():
    v = old_failures.compare(out("a", stopped=True), out("a", stopped=True))
    assert old_failures.landed(v, "dev") == ("1 test that already failed on dev still fails. They stop at a failure, so new "
                                             "failures may be hidden behind it")


def test_a_record_counts_for_its_commit_and_command_only():
    text = old_failures.dump("abc", "make test", out("a"))
    assert old_failures.load(text, "abc", "make test") == out("a")
    for args in ((text, "abd", "make test"), (text, "abc", "make"), (None, "abc", "make test"), ("{", "abc", "make test"),
                 ('{"sha": "abc"}', "abc", "make test")):
        assert old_failures.load(*args) is None
