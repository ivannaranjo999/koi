import sqlite3
import sys
import textwrap

from koi import fixed_values, sweep as sw
from koi.runners.local import LocalRunner
from koi.store import Store


class Stub:
    def __init__(self, *results):
        self.results, self.calls = list(results), []

    def run_command(self, ws, command, timeout_s, cpus=None):
        self.calls.append(command)
        return self.results.pop(0) if len(self.results) > 1 else self.results[0]


FAIL = (1, "FAILED tests/test_a.py::test_x - assert 0\n1 failed, 2 passed")


def test_all_pass():
    r = sw.sweep(Stub((0, "3 passed")), ".", "pytest -q", 10)
    assert r.ok and not r.failing and not r.flaky and r.command == "pytest -q"


def test_always_failing(monkeypatch):
    monkeypatch.setattr(fixed_values, "SWEEP_RERUNS", 2)
    s = Stub(FAIL)
    r = sw.sweep(s, ".", "pytest -q", 10)
    assert not r.ok and r.failing == ["tests/test_a.py::test_x"] and r.flaky == []
    assert len(s.calls) == 3 and s.calls[1].endswith("tests/test_a.py::test_x")


def test_flaky():
    r = sw.sweep(Stub(FAIL, (0, "1 passed")), ".", "pytest -q", 10)
    assert r.ok and r.flaky == ["tests/test_a.py::test_x"] and r.failing == []


def test_unparsable_failure_is_suite(monkeypatch):
    monkeypatch.setattr(fixed_values, "SWEEP_RERUNS", 1)
    assert sw.parse_failures("boom", 2) == ["<suite>"]
    assert sw.parse_failures("all fine", 0) == []
    s = Stub((2, "boom"))
    r = sw.sweep(s, ".", "make test", 10)
    assert r.failing == ["<suite>"] and s.calls == ["make test", "make test"]


def test_timeout_not_rerun():
    s = Stub((124, "timed out after 10s"))
    r = sw.sweep(s, ".", "pytest -q", 10)
    assert not r.ok and r.failing == ["<suite>"] and len(s.calls) == 1


def test_the_whole_run_uses_its_parallel_form():
    seen = []

    class Runner:
        def run_command(self, ws, command, timeout_s, cpus=None):
            seen.append((command, cpus))
            return 124, "timed out"

    assert sw.sweep(Runner(), None, "pytest -q", 5, full="pytest -q -n 4", cpus="4").timed_out
    assert seen == [("pytest -q -n 4", "4")]


def test_rerun_command_and_fingerprint():
    assert sw.rerun_command("make test", ["a::b"]) == "make test"
    assert sw.rerun_command("pytest -q", ["a.py::b[x y]"]) == "pytest -q 'a.py::b[x y]'"
    assert sw.fingerprint("main", "a::b") == "sweep:main:a::b"


def test_output_tail_limited():
    r = sw.sweep(Stub((0, "x" * 9000)), ".", "pytest", 10)
    assert len(r.output_tail) == 3000


def test_real_suite_failing_and_flaky(tmp_path):
    (tmp_path / "test_f.py").write_text(textwrap.dedent("""
        import pathlib
        def test_bad():
            assert 0
        def test_flaky():
            p = pathlib.Path(__file__).with_name("count")
            n = int(p.read_text()) if p.exists() else 0
            p.write_text(str(n + 1))
            assert n >= 1
        def test_ok():
            pass
    """))
    cmd = f"{sys.executable} -m pytest -q -p no:cacheprovider"
    r = sw.sweep(LocalRunner.__new__(LocalRunner), tmp_path, cmd, 120)
    assert r.failing == ["test_f.py::test_bad"] and r.flaky == ["test_f.py::test_flaky"] and not r.ok


def test_store_sweeps_and_old_db(tmp_path):
    p = tmp_path / "old.db"
    c = sqlite3.connect(p)
    c.execute("CREATE TABLE state (key TEXT PRIMARY KEY, value TEXT)")
    c.commit(); c.close()
    st = Store(p)
    assert st.recent_sweeps() == []
    st.add_sweep("main", "abc", True, [], [], 1.5, "pytest -q")
    st.add_sweep("dev", "def", False, ["a::b"], ["c::d"], 2.0, "pytest -q")
    rows = st.recent_sweeps()
    assert [r["branch"] for r in rows] == ["dev", "main"]
    assert rows[0]["failing"] == ["a::b"] and rows[0]["flaky"] == ["c::d"] and rows[1]["ok"] is True
    assert [r["sha"] for r in st.recent_sweeps("main")] == ["abc"]
    assert len(st.recent_sweeps(limit=1)) == 1
