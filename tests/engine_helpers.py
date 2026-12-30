"""Shared helpers for the tests/test_engine*.py files."""

import time

from koi import deploy_process
from koi.budget import Gate
from koi.engine import Engine
from koi.store import Store

from conftest import FakeRunner, git, settle, write_result


class FixedBudget:
    def __init__(self, allowed=2, resume_at=None):
        self.allowed, self.resume_at = allowed, resume_at

    def gate(self, fresh=False):
        return Gate(self.allowed, "test", self.resume_at)

    def ticket_over_budget(self, tid):
        return False

    def run_budget_usd(self, tid):
        return None


def no_resolver(monkeypatch):
    """No tries for the conflict resolver: every conflict goes to the builder (test_conflicts.py covers the resolver)."""
    monkeypatch.setattr("koi.engine_parts.resolver.RESOLVER_TRIES", 0)


def make_engine(cfg, script, budget=None):
    store = Store(cfg.db_path)
    return Engine(cfg, runner=FakeRunner(script), budget=budget or FixedBudget(),
                  notifier=lambda *a, **k: store.event("notice", a[0]), store=store)


def happy_agent(role, spec, verdicts=None):
    repo = spec.workdir / "repo"
    if role == "planner":
        write_result(spec, {"status": "success", "summary": "plan"}, "# plan\nstep 1\n")
    elif role in ("programmer", "builder"):
        (repo / "feature.py").write_text(f"print('hi')  # run {spec.run_id}\n")
        git("add", ".", cwd=repo)
        git("commit", "-q", "-m", f"{spec.ticket_id}: feature", cwd=repo)
        (spec.workdir / "out" / "proof").mkdir(parents=True, exist_ok=True)
        (spec.workdir / "out" / "proof" / "run.txt").write_text("$ python feature.py\nhi\n")
        write_result(spec, {"status": "success", "summary": "built"})
    elif role == "reviewer":
        assert "feature.py" in (spec.workdir / "ctx" / "diff.patch").read_text()
        verdict = verdicts.pop(0) if verdicts else "approve"
        write_result(spec, {"status": "success", "verdict": verdict, "summary": "reviewed"})
    elif role == "tester":
        write_result(spec, {"status": "success", "verdict": "pass", "summary": "tested"})


def run_until_quiet(engine, ticks=20):
    for _ in range(ticks):
        engine.tick()
        settle(engine)


def _planned(e):
    t = e.board.create("Job")
    e.board.update(t.id, status="planned", role="programmer")
    return t


def late_pid(monkeypatch, folder, step):
    """As if a running command wrote its pid file right after koi's next read of it: that read finds none."""
    end = time.monotonic() + 15
    while deploy_process.pid(folder, step) is None:
        assert time.monotonic() < end, "the command did not start"
        time.sleep(0.01)
    real, reads = deploy_process.pid, []

    def pid(folder, step):
        reads.append(step)
        return None if len(reads) == 1 else real(folder, step)

    monkeypatch.setattr(deploy_process, "pid", pid)
