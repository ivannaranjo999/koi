"""Guard (T-323): Engine.schedule and Supervisor.schedule must not drift apart again."""

import ast
import inspect
import textwrap

from koi.engine import Engine
from koi.supervisor import Supervisor

# steps that differ by design (name -> why); keep empty unless there is a real reason
ALLOWED: dict[str, str] = {
    "candidates": "both call it; listed only for clarity",
    "try_start": "both start tickets",
}


def _calls(fn, self_only: bool) -> set[str]:
    tree = ast.parse(textwrap.dedent(inspect.getsource(fn)))
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute):
            if self_only:
                base = n.func.value
                while isinstance(base, ast.Attribute):
                    base = base.value
                if not (isinstance(base, ast.Name) and base.id == "self"):
                    continue
            out.add(n.func.attr)
    return out


def test_supervisor_schedule_runs_every_engine_schedule_step():
    missing = sorted(_calls(Engine.schedule, True) - _calls(Supervisor.schedule, False) - set(ALLOWED))
    assert not missing, (f"Engine.schedule calls {missing} but Supervisor.schedule (used by `koi up`) does not: "
                         "add the step to Engine.prepare_schedule (shared) or to Supervisor.schedule")


def test_engine_schedule_starts_with_the_shared_prepare_step():
    tree = ast.parse(textwrap.dedent(inspect.getsource(Engine.schedule)))
    first = next(n for n in ast.walk(tree) if isinstance(n, ast.Call))
    assert first.func.attr == "prepare_schedule"
    assert "prepare_schedule" in _calls(Supervisor.schedule, False)


def test_both_loops_run_the_shared_tick_steps():
    """Guard (T-337): Supervisor.tick (`koi up`) skipped 12 of Engine.tick's steps, among them starting waiting
    full checks, so Testing piled up. Both loops must run Engine.tick_steps and nothing per-project of their own."""
    eng = _calls(Engine.tick, True)
    assert eng <= {"tick_steps", "schedule"}, f"Engine.tick calls {sorted(eng - {'tick_steps', 'schedule'})} " \
        "directly: put per-tick steps in Engine.tick_steps so `koi up` runs them too"
    src = inspect.getsource(Supervisor.tick)
    assert 'tick_steps("before")' in src and 'tick_steps("after")' in src


def test_tick_steps_cover_the_known_steps(tmp_path):
    names = set()
    for phase in ("before", "after"):
        for n in ast.walk(ast.parse(textwrap.dedent(inspect.getsource(Engine.tick_steps)))):
            if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "self":
                names.add(n.attr)
    for step in ("resume_checks", "reload_config", "_poll_bot", "_scan_outcomes", "maybe_daily_digest",
                 "auto_release", "run_idle_jobs", "update_state", "runner_gate_tick", "check_runs"):
        assert step in names, step
