"""T-523: the rules that tell a looping or stuck agent from one at work, each with a near miss."""

import json

import pytest

from koi import feed, run_warnings
from koi.run_warnings import Limits

from test_run_signals import answer, edit, use

NEEDS_OK = "This command requires approval"
NOT_GRANTED = "Claude requested permissions to write to /etc/x, but you haven't granted it yet."
OUTSIDE = "ls in '/etc' was blocked. For security, Claude Code may only list files in the allowed working directories."


def read(tmp_path, *events):
    p = tmp_path / "stream.jsonl"
    p.write_text("\n".join(map(json.dumps, events)))
    return feed.read(p)


def bash(key, command, text="ok", error=False):
    return [use(key, "Bash", {"command": command}), answer(key, text, error)]


def found(tmp_path, *events, clean=str, role=""):
    return {w["code"]: w["text"] for w in run_warnings.from_feed(read(tmp_path, *events), clean, role)["found"]}


def many(n, command="cat a.txt", start=0):
    return [e for i in range(start, start + n) for e in bash(f"c{i}", command)]


def test_same_command_three_times_and_a_pending_call_counts(tmp_path):
    want = {"same_command": "Same command 3 times, no edit between: cat a.txt"}
    assert found(tmp_path, *many(3)) == want
    assert found(tmp_path, *many(2), use("p", "Bash", {"command": "cat a.txt"})) == want


def test_same_command_near_misses(tmp_path):
    tests = [e for i in range(4) for e in [*bash(f"t{i}", "pytest -q", "1 passed in 1s"), *edit(f"e{i}", "/work/repo/a.py")]]
    assert found(tmp_path, *tests) == {}  # tests after each edit are normal work
    assert found(tmp_path, *many(2)) == {}
    others = [e for i in range(8) for e in bash(f"o{i}", f"cat {i}.txt")]
    assert found(tmp_path, *many(1), *others, *many(2, start=1)) == {}  # one of the three is too long ago
    assert found(tmp_path, *many(2), *bash("s", "sed -i s/a/b/ a.txt"), *many(1, start=2)) == {}  # edited by the shell
    reads = [e for i in range(3) for e in (use(f"r{i}", "Read", {"file_path": "/work/repo/a.py"}), answer(f"r{i}"))]
    assert found(tmp_path, *reads) == {}  # not a command


def test_a_failed_edit_does_not_excuse_a_loop(tmp_path):
    broken = [use("e", "Edit", {"file_path": "a.py", "old_string": "a", "new_string": "b"}), answer("e", "no match", True)]
    assert "same_command" in found(tmp_path, *many(2), *broken, *many(1, start=2))


def test_the_command_is_cleaned_and_short(tmp_path):
    text = found(tmp_path, *many(3, "cd /work/repo && curl -H hunter2 " + "x" * 90),
                 clean=lambda t: t.replace("hunter2", "***"))["same_command"]
    assert "curl -H ***" in text and "hunter2" not in text and "cd /work" not in text and text.endswith("...")


@pytest.mark.parametrize("failed, warns", [(5, True), (4, False)])
def test_errors(tmp_path, failed, warns):
    events = [e for i in range(8) for e in bash(f"c{i}", f"cat {i}", "cat: no such file", error=i < failed)]
    got = found(tmp_path, *events)
    assert got == ({"errors": "5 of the last 8 steps failed"} if warns else {})
    if warns:  # an open call is not finished, and good steps end the warning
        assert "errors" in found(tmp_path, *events, use("p", "Bash", {"command": "ls"}))
        assert found(tmp_path, *events, *bash("g", "cat good")) == {}


@pytest.mark.parametrize("text", [NEEDS_OK, NOT_GRANTED, OUTSIDE, f"<tool_use_error>{NEEDS_OK}</tool_use_error>",
                                  "Permission to use Bash with command git push has been denied."])
def test_blocked(tmp_path, text):
    twice = [*bash("a", "x 1", text, True), *bash("b", "x 2", text, True)]
    assert found(tmp_path, *twice, role="reviewer") == {"blocked": "2 tool calls not allowed for the reviewer; it goes on another way"}
    assert found(tmp_path, *twice) == {"blocked": "2 tool calls not allowed for the agent; it goes on another way"}
    assert found(tmp_path, *twice[:2]) == {}


def test_refused_calls_are_no_failed_steps(tmp_path):
    refused = [e for i in range(4) for e in bash(f"r{i}", f"x {i}", NEEDS_OK, True)]
    failed = [e for i in range(5) for e in bash(f"f{i}", f"cat {i}", "cat: no such file", True)]
    assert set(found(tmp_path, *refused, *failed[:8])) == {"blocked"}  # 8 errors, only 4 of them failed
    assert set(found(tmp_path, *refused, *failed)) == {"blocked", "errors"}


@pytest.mark.parametrize("text, error", [
    ("Exit code 1\ncat: /etc/shadow: Permission denied", True), ("bash: ./run: Permission denied", True),
    (f"Exit code 1\nlog: {NEEDS_OK}", True), (NEEDS_OK, False)])
def test_an_ordinary_error_is_not_a_refusal(tmp_path, text, error):
    assert found(tmp_path, *bash("a", "x 1", text, error), *bash("b", "x 2", text, error), *bash("c", "x 3", text, error)) == {}


def clock(seen=None, quiet=0, unchanged=0, writes=True, limits=Limits(10, 20)):
    return {w["code"]: w["text"] for w in run_warnings.from_clock(seen or {}, quiet, unchanged, writes, limits)}


def test_no_output_names_the_open_command(tmp_path):
    seen = run_warnings.from_feed(read(tmp_path, use("t", "Bash", {"command": "cd /work/repo && pytest -q tests/slow.py"})))
    assert seen["found"] == []
    assert clock(seen, quiet=720) == {"no_output": "No output for 12 min, still running: pytest -q tests/slow.py"}
    assert clock(quiet=600) == {"no_output": "No output for 10 min"}
    assert clock(seen, quiet=599) == {}


def test_no_change_only_for_roles_that_write_code_and_not_at_the_end(tmp_path):
    assert clock(unchanged=1260) == {"no_change": "No file changed for 21 min"}
    assert clock(unchanged=1199) == clock(unchanged=1260, writes=False) == {}
    handoff = run_warnings.from_feed(read(tmp_path, *edit("h", "/work/out/handoff.md")))
    commit = run_warnings.from_feed(read(tmp_path, *bash("c", "git commit -m x")))
    assert clock(handoff, unchanged=1260) == clock(commit, unchanged=1260) == {}


def test_zero_turns_the_time_rules_off():
    assert clock(quiet=1e6, unchanged=1e6, limits=Limits(0, 0)) == {}


def test_only_edits_of_the_project_count(tmp_path):
    got = read(tmp_path, *edit("a", "/work/repo/a.py"), *edit("h", "/work/out/handoff.md"), *bash("s", "sed -i s/a/b/ b.py"),
               use("p", "Write", {"file_path": "/work/repo/c.py", "content": "x"}))
    assert run_warnings.edits(got) == 2


@pytest.mark.parametrize("raw", [None, "broken", "[1]", '{"7": 3}'])
def test_an_unreadable_state_has_no_warnings(raw):
    state = run_warnings.saved(type("S", (), {"get": lambda self, key: raw})())
    assert run_warnings.of_run(state, 7) == []
