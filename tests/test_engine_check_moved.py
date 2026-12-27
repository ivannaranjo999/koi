"""The work branch moved: a passed full check is kept unless overlapping files landed."""
import json
import threading

import pytest
from conftest import git, settle
from test_engine import run_until_quiet
from test_engine_check import _flow
from workflows import old_roles


@pytest.fixture(autouse=True)
def old_workflow(cfg):
    """The full check runs after the tester passes."""
    cfg.workflow = old_roles()


def _to_marker(e, t):
    for _ in range(8):
        e.tick()
        if e.store.get(f"check:{t.id}"):
            return


def _commit_on(cfg, branch, name, text):
    git("checkout", "-q", branch, cwd=cfg.repo)
    (cfg.repo / name).write_text(text)
    git("add", ".", cwd=cfg.repo); git("commit", "-q", "-m", f"change {name}", cwd=cfg.repo)
    git("checkout", "-q", "main", cwd=cfg.repo)


def test_overlapping_landing_verifies_again(cfg):
    (cfg.repo / "shared.py").write_text("a = 1\n\n\n\n\n\nz = 1\n")
    git("add", ".", cwd=cfg.repo); git("commit", "-q", "-m", "shared", cwd=cfg.repo)
    e, t = _flow(cfg, auto_merge=False)
    run_until_quiet(e)
    _commit_on(cfg, e.board.get(t.id).meta["branch"], "shared.py", "a = 2\n\n\n\n\n\nz = 1\n")
    rec = json.loads(e.store.get(f"check_result:{t.id}"))
    rec["sha"] = git("rev-parse", e.board.get(t.id).meta["branch"], cwd=cfg.repo).strip()
    e.store.set(f"check_result:{t.id}", json.dumps(rec | {"tree": "stale"}))
    _commit_on(cfg, "main", "shared.py", "a = 1\n\n\n\n\n\nz = 2\n")
    e.merge(e.board.get(t.id)); settle(e)
    assert e.runner.verified == ["make test", "make test"]
    assert e.board.get(t.id).status == "done"


def test_old_record_and_marker_without_base(cfg):
    e, t = _flow(cfg, auto_merge=False)
    e.runner.command_gate = threading.Event()
    _to_marker(e, t)
    st = json.loads(e.store.get(f"check:{t.id}"))
    st.pop("base", None)
    e.runner.command_gate.set(); settle(e)
    e.board.update(t.id, status="testing")
    e.store.set(f"check:{t.id}", json.dumps(st))
    e.resume_checks(); settle(e)
    assert e.board.get(t.id).status == "ready_to_merge"
    rec = json.loads(e.store.get(f"check_result:{t.id}"))
    rec.pop("base"); rec.pop("sha")
    e.store.set(f"check_result:{t.id}", json.dumps(rec))
    _commit_on(cfg, "main", "other.py", "y = 2\n")
    e.merge(e.board.get(t.id)); settle(e)
    assert e.runner.verified == ["make test"] * 3  # tree equality only: verified again
    assert e.board.get(t.id).status == "done"


@pytest.mark.parametrize("path", ["separate", "shared"])
def test_two_ready_tickets_one_check_each(cfg, path):
    (cfg.repo / "shared.py").write_text("a = 1\n\n\n\n\n\nz = 1\n")
    (cfg.repo / "CHANGELOG.md").write_text("# Changelog\n")
    git("add", ".", cwd=cfg.repo); git("commit", "-q", "-m", "base", cwd=cfg.repo)
    cfg.limits.max_checks = 1
    e, a = _flow(cfg, auto_merge=False, release="manual")  # a release would run verify too
    b = e.board.create("Another feature")
    e.runner.command_gate = threading.Event()
    e.runner.command_gate.set()
    run_until_quiet(e)
    # both in testing with a pending check, each with its own change
    e.runner.verified.clear()
    started = len(e.runner.started)
    for i, t in enumerate((a, b)):
        branch = e.board.get(t.id).meta["branch"]
        name = f"f{i}.py" if path == "separate" else "shared.py"
        text = f"x = {i}\n" if path == "separate" else ["a = 2\n\n\n\n\n\nz = 1\n", "a = 1\n\n\n\n\n\nz = 2\n"][i]
        git("branch", "-f", branch, "main", cwd=cfg.repo)  # drop the fake programmer's shared feature.py
        _commit_on(cfg, branch, name, text)
        _commit_on(cfg, branch, "CHANGELOG.md", f"# Changelog\n- {t.id}\n")
        e.store.set(f"check_result:{t.id}", None)
        e.board.update(t.id, status="testing")
        e.store.set(f"check:{t.id}", json.dumps({"sha": "0", "tree": "0", "cmd": "make test", "tries": 0, "after": 0}))
    e.cfg.git.auto_merge = True
    for _ in range(12):
        e.tick(); settle(e)
    assert [e.board.get(t.id).status for t in (a, b)] == ["done", "done"]
    assert len(e.runner.verified) == 2 and len(e.runner.started) == started


def test_merge_during_check_waits_then_refreshes(cfg):
    e, t = _flow(cfg, auto_merge=False)
    e.runner.command_gate = threading.Event()
    _to_marker(e, t)
    branch = e.board.get(t.id).meta["branch"]
    tip = git("rev-parse", branch, cwd=cfg.repo)
    _commit_on(cfg, "main", "other.py", "y = 2\n")
    assert e.integrate_early()[t.id] == "busy"
    assert git("rev-parse", branch, cwd=cfg.repo) == tip
    e.runner.command_gate.set(); settle(e); settle(e)
    assert e.board.get(t.id).status == "ready_to_merge"
    assert git("rev-parse", branch, cwd=cfg.repo) != tip
    assert not any(ev["kind"] == "check_stale" for ev in e.store.events(50))


@pytest.mark.parametrize("name,again", [("other.py", False), ("shared.py", True)])
def test_failed_check_and_landing(cfg, name, again):
    e, t = _flow(cfg, auto_merge=False)
    e.runner.command_gate = threading.Event()
    e.runner.verify_result = (1, "FAILED")
    _to_marker(e, t)
    _commit_on(cfg, e.board.get(t.id).meta["branch"], "shared.py", "mine\n")
    st = json.loads(e.store.get(f"check:{t.id}"))
    st["sha"] = git("rev-parse", e.board.get(t.id).meta["branch"], cwd=cfg.repo).strip()
    e.store.set(f"check:{t.id}", json.dumps(st))
    _commit_on(cfg, "main", name, "landed\n")
    e.runner.command_gate.set(); settle(e)
    assert bool(e.store.get(f"check:{t.id}")) is again
    assert (e.board.get(t.id).status == "testing") is again
