"""A test that fails only now and then does not cost a resolved merge."""

import pytest

from conftest import git, settle
from test_conflicts import _replace, _scenario, resolving_agent
from test_engine import make_engine

from koi import sweep

CMD = "PYTHONPATH=src python3 -m pytest -q"
FAIL = "FAILED tests/test_a.py::test_x - TimeoutError\n1 failed, 9 passed in 3.10s\n"


def _resolved_merge(cfg, tmp_path, results):
    """T's conflict is resolved by the agent; the verify runs answer with `results`, in order."""
    cfg.commands.verify = "pytest -q"
    e, t, remote = _scenario(cfg, tmp_path, resolving_agent(), {"app.py": _replace(1, "base\n")},
                             {"app.py": _replace(1, "feature\n")})
    left = list(results)
    e.runner.verify_result = lambda command: left.pop(0)
    e.merge(t)
    settle(e)
    e.check_runs()
    settle(e)  # the full verify
    return e, t, remote


def test_an_unreliable_test_keeps_the_resolution(cfg, tmp_path):
    e, t, remote = _resolved_merge(cfg, tmp_path, [(1, FAIL), (0, "1 passed in 0.10s")])
    assert e.board.get(t.id).status == "ready_to_merge"
    settle(e)  # the failed test alone
    assert e.runner.verified[-1] == "pytest -q tests/test_a.py::test_x"
    assert e.board.get(t.id).status == "done" and [r for r, _ in e.runner.started] == ["resolver"]
    assert "base and feature" in git("show", "main:app.py", cwd=remote)
    assert "unreliable test" in e.board.get(t.id).path.read_text()


def test_a_test_that_fails_again_goes_to_the_builder(cfg, tmp_path):
    e, t, remote = _resolved_merge(cfg, tmp_path, [(1, FAIL), (1, FAIL)])
    settle(e)
    assert len(e.runner.verified) == 2  # one rerun only
    assert e.board.get(t.id).status == "in_progress"
    assert "feature" not in git("show", "main:app.py", cwd=remote)


@pytest.mark.parametrize("command, output, related, want", [
    (CMD, FAIL, False, f"{CMD} tests/test_a.py::test_x"),
    (CMD, FAIL, True, f"{CMD} tests/test_a.py::test_x && {CMD}"),  # the related tests failed: the suite never ran
    (CMD, "5 passed in 1.00s\n" + FAIL, True, f"{CMD} tests/test_a.py::test_x"),
    (CMD, FAIL + "!!! stopping after 1 failures !!!", False, f"{CMD} tests/test_a.py::test_x && {CMD}"),
    (CMD, FAIL + "!!! Interrupted: 1 error during collection !!!", False, f"{CMD} tests/test_a.py::test_x && {CMD}"),
    ("ruff check && pytest", FAIL, False, "ruff check && pytest tests/test_a.py::test_x"),
    ("pytest && npm test", FAIL, False, None),
    ("pytest a && pytest b", FAIL, False, None),
    ("pytest; true", FAIL, False, None),
    ("make test", FAIL, False, None),
    (CMD, "Segmentation fault", False, None),
    (CMD, "".join(f"FAILED t.py::t{i} - x\n" for i in range(6)), False, None),
])
def test_what_is_run_again(command, output, related, want):
    got = sweep.confirm_command(command, output, related)
    assert (got and got[0]) == want


def test_a_repeated_suite_runs_in_its_parallel_form():
    got = sweep.confirm_command("pytest -q", FAIL, True, full="pytest -q -n 6")
    assert got == ("pytest -q tests/test_a.py::test_x && pytest -q -n 6", ["tests/test_a.py::test_x"])


def test_another_engine_does_not_delete_a_running_merge(cfg):
    """`koi create release` and the dashboard build an Engine while the koi process tests a merge."""
    ws = cfg.runs_dir / "merge-T-009"
    ws.mkdir(parents=True)
    e = make_engine(cfg, lambda role, spec: None)
    assert ws.is_dir()
    e.clear_stale_workspaces()  # what the koi process itself does when it starts
    assert not ws.exists()


def test_a_normal_merge_is_not_sent_back_for_an_unreliable_test(cfg, tmp_path):
    cfg.commands.verify = "pytest -q"
    e, t, _ = _scenario(cfg, tmp_path, resolving_agent(), {"app.py": _replace(1, "base\n")}, {"app.py": _replace(7, "feature\n")})
    left = [(1, FAIL), (0, "1 passed in 0.10s")]
    e.runner.verify_result = lambda command: left.pop(0)
    e.merge(t)
    settle(e)
    settle(e)
    assert e.board.get(t.id).status == "done" and not e.board.get(t.id).meta.get("bounces")


def test_a_timeout_runs_again_and_asks_a_human_after_three(cfg, tmp_path):
    cfg.commands.verify = "pytest -q"
    e, t, _ = _scenario(cfg, tmp_path, resolving_agent(), {"app.py": _replace(1, "base\n")}, {"app.py": _replace(7, "feature\n")})
    e.runner.verify_result = (124, "timed out after 1200s")
    for want in ("ready_to_merge", "ready_to_merge", "needs_human"):
        e.sync_remote()  # not forced: it does not wait for the 5 minutes
        settle(e)
        assert e.board.get(t.id).status == want
    assert not e.board.get(t.id).meta.get("bounces")


def test_a_ticket_that_becomes_ready_is_merged_at_the_next_tick(cfg, tmp_path):
    e, t, _ = _scenario(cfg, tmp_path, resolving_agent(), {"app.py": _replace(1, "base\n")}, {"app.py": _replace(7, "feature\n")})
    e.board.update(t.id, status="review")
    e.sync_remote()
    e.board.update(t.id, status="ready_to_merge")
    e.sync_remote()
    settle(e)
    assert e.board.get(t.id).status == "done"
