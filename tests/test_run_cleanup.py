"""Every ended run loses its repo copy and home, also when koi fails while processing it (T-399)."""
import pytest

from conftest import git, write_result
from engine_helpers import _planned, happy_agent, make_engine
from koi.executors import get as get_executor


def _dirs(e, run):
    return [d for d in ("data", "repo", "home") if (e.cfg.runs_dir / _name(run) / d).exists()]


def _name(run):
    return f"{run['id']:05d}-{run['ticket_id']}-{run['role']}"


def _boom(*a, **k):
    raise RuntimeError("kaboom")


def _started(cfg, agent=happy_agent):
    e = make_engine(cfg, agent)
    t = _planned(e)
    e.start_run(t, "builder")
    run = e.store.active_runs()[0]
    assert _dirs(e, run) == ["repo", "home"]
    return e, t.id, run


@pytest.mark.parametrize("where", ["_record_mcp_usage", "_save_work", "_after_coding"])
def test_exception_while_finishing_removes_copies(cfg, monkeypatch, where):
    e, tid, run = _started(cfg)
    real, calls = getattr(e, where), []

    def fail_once(*a, **k):
        calls.append(1)
        return _boom() if len(calls) == 1 else real(*a, **k)
    monkeypatch.setattr(e, where, fail_once)
    e.check_runs()
    run = e.store.run(run["id"])
    assert _dirs(e, run) == [] and (e.cfg.runs_dir / _name(run) / "out" / "result.json").exists()
    assert run["status"] != "running" and run["ended_at"] and run["outcome"] == "finish_error"
    t = e.board.get(tid)
    assert t.status == "needs_human"
    assert "feature.py" in git("ls-tree", "--name-only", t.meta["branch"], cwd=cfg.repo)  # the work is saved first


def test_unreadable_handoff_is_a_finish_error(cfg):
    """A folder in its place cannot be read. Bytes that are not UTF-8 can: see tests/test_old_encodings.py."""
    def agent(role, spec):
        write_result(spec, {"status": "success", "summary": "x"})
        (spec.workdir / "out" / "handoff.md").unlink()
        (spec.workdir / "out" / "handoff.md").mkdir()
        (spec.workdir / "repo" / "left.py").write_text("x = 1\n")  # never committed by the agent
    e, tid, run = _started(cfg, agent)
    e.check_runs()
    assert _dirs(e, run) == [] and e.board.get(tid).status == "needs_human"
    assert "left.py" in git("ls-tree", "--name-only", e.board.get(tid).meta["branch"], cwd=cfg.repo)


def test_missing_ticket_and_parse_error(cfg, monkeypatch):
    e, tid, run = _started(cfg)
    monkeypatch.setattr(type(get_executor(run["tool"])), "parse_usage", _boom)
    e.board.get(tid).path.unlink()
    e.check_runs()
    assert _dirs(e, run) == [] and e.store.run(run["id"])["status"] == "failed"


def test_copy_is_kept_while_the_run_is_not_ended(cfg, monkeypatch):
    """The work could not be saved, or koi is being killed: the next check finishes the run."""
    for exc in (OSError("disk full"), KeyboardInterrupt()):
        e, tid, run = _started(cfg)
        with monkeypatch.context() as m:
            def fail(*a, **k):
                raise exc
            m.setattr(e, "_save_work", fail)
            with pytest.raises(type(exc)):
                e.finish_run(run)
            assert _dirs(e, run) == ["repo", "home"] and e.store.run(run["id"])["status"] == "running"
        e.check_runs()
        assert _dirs(e, run) == [] and e.store.run(run["id"])["outcome"] == "success"


def test_runner_cleanup_error_still_removes_copies(cfg, monkeypatch):
    e, _, run = _started(cfg)
    monkeypatch.setattr(e.runner, "cleanup", _boom)
    e.check_runs()
    assert _dirs(e, run) == [] and e.store.events_of_kind("cleanup_error")


def test_resolver_error_counts_a_try_and_keeps_the_ticket_ready(cfg, monkeypatch):
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Job")
    e.board.update(t.id, status="ready_to_merge")
    rid = e.store.add_run(t.id, "resolver", "haiku")
    wd = cfg.runs_dir / f"{rid:05d}-{t.id}-resolver"
    for d in ("repo", "home", "out"):
        (wd / d).mkdir(parents=True)
    (wd / "out" / "exit_code").write_text("0")
    e.store.update_run(rid, workdir=str(wd), handle="h")
    monkeypatch.setattr(e, "_finish_resolver", _boom)
    e.check_runs()
    assert _dirs(e, e.store.run(rid)) == [] and e.store.run(rid)["status"] == "failed"
    assert e.board.get(t.id).status == "ready_to_merge"
    assert '"tries": 1' in e.store.get(f"resolver:{t.id}")


def test_failed_start_removes_copies(cfg, monkeypatch):
    e = make_engine(cfg, happy_agent)
    monkeypatch.setattr(e.runner, "start", _boom)
    with pytest.raises(RuntimeError):
        e.start_run(_planned(e), "builder")
    assert _dirs(e, e.store.runs()[0]) == []


def test_startup_sweep_removes_only_ended_runs(cfg):
    e, _, live = _started(cfg)
    root = cfg.runs_dir

    def folder(name):
        (root / name / "repo").mkdir(parents=True)
        (root / name / "home").mkdir()
        (root / name / "out").mkdir()
        return root / name
    ended = e.store.add_run("T-050", "planner", "haiku")
    e.store.update_run(ended, status="failed")
    left = folder(f"{ended:05d}-T-050-planner")
    other = folder(f"{ended:05d}-T-051-planner")  # same number, another ticket: not this store's run
    unknown = folder("09999-T-052-planner")
    scratch = folder("check-T-050")
    e.sweep_run_copies()
    assert not (left / "repo").exists() and not (left / "home").exists() and (left / "out").exists()
    assert all((d / "repo").exists() for d in (other, unknown, scratch))
    assert _dirs(e, live) == ["repo", "home"]
    assert str(ended) in e.store.events_of_kind("run_copies_removed")[0]["message"]
    (left / "repo").mkdir()
    e.sweep_run_copies()  # once per process
    assert (left / "repo").exists()


def test_first_tick_sweeps(cfg):
    e = make_engine(cfg, happy_agent)
    rid = e.store.add_run("T-050", "planner", "haiku")
    e.store.update_run(rid, status="finished")
    repo = cfg.runs_dir / f"{rid:05d}-T-050-planner" / "repo"
    repo.mkdir(parents=True)
    e.tick()
    assert not repo.exists()
