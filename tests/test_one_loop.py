"""Guard (T-339): koi has one loop. Engine.tick / Engine.schedule only run a one-project Supervisor."""

import ast
import inspect
import pathlib
import textwrap

import koi
from koi.engine import Engine
from koi.supervisor import Supervisor

from test_engine import make_engine


def test_run_forever_is_defined_only_in_supervisor():
    found = []
    for f in pathlib.Path(koi.__file__).parent.rglob("*.py"):
        for n in ast.walk(ast.parse(f.read_text())):
            if isinstance(n, ast.ClassDef):
                found += [(n.name, f.name) for m in n.body if isinstance(m, ast.FunctionDef) and m.name == "run_forever"]
    assert found == [("Supervisor", "supervisor.py")], found


def _calls(fn) -> set[str]:
    tree = ast.parse(textwrap.dedent(inspect.getsource(fn)))
    return {n.func.attr for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}


def test_engine_tick_and_schedule_only_delegate():
    banned = {"tick_steps", "try_start", "try_start_unmetered", "start_fallbacks", "gate", "candidates",
              "prepare_schedule", "note_gate"}
    for fn in (Engine.tick, Engine.schedule):
        assert not _calls(fn) & banned, fn.__name__
    assert _calls(Engine.tick) == {"tick_engines", "_solo_supervisor"}
    assert _calls(Engine.schedule) == {"schedule", "_solo_supervisor"}


def test_engine_tick_and_schedule_run_the_supervisor_path(cfg, monkeypatch):
    e = make_engine(cfg, lambda *a, **k: None)
    seen = []
    monkeypatch.setattr(Supervisor, "schedule", lambda self: seen.append("schedule"))
    monkeypatch.setattr(Supervisor, "tick_engines", lambda self: seen.append("tick_engines"))
    e.tick()
    e.schedule()
    assert seen == ["tick_engines", "schedule"]


def test_supervisor_tick_runs_tick_engines():
    assert "tick_engines" in _calls(Supervisor.tick)


def test_tick_steps_cover_the_known_steps():
    names = set()
    for n in ast.walk(ast.parse(textwrap.dedent(inspect.getsource(Engine.tick_steps)))):
        if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "self":
            names.add(n.attr)
    for step in ("resume_checks", "reload_config", "_poll_bot", "_scan_outcomes", "maybe_daily_digest",
                 "auto_release", "run_idle_jobs", "update_state", "runner_gate_tick", "check_runs",
                 "deploy_tick", "remote_data_tick"):
        assert step in names, step
