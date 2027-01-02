"""A running koi on real project files: a Supervisor with a real Engine, budget and DockerRunner, where only the
`docker` command is faked (its calls are recorded)."""

import os
import subprocess

import yaml

from koi import config as config_mod, paths
from koi.engine import Engine
from koi.supervisor import Supervisor

NAME = "demo"


def fake_docker(monkeypatch) -> list[list[str]]:
    calls, real = [], subprocess.run

    def run(args, *a, **kw):
        if not (isinstance(args, list) and args and args[0] == "docker"):
            return real(args, *a, **kw)
        calls.append(list(args))
        return subprocess.CompletedProcess(args, 0, {"run": "ok\n", "inspect": "true 0\n"}.get(args[1], ""), "")

    monkeypatch.setattr(subprocess, "run", run)
    return calls


def _nest(values: dict) -> dict:
    """{"a.b": 1} -> {"a": {"b": 1}}"""
    out: dict = {}
    for key, value in values.items():
        *parents, last = key.split(".")
        at = out
        for part in parents:
            at = at.setdefault(part, {})
        at[last] = value
    return out


def _write(path, data: dict) -> None:
    before = path.stat().st_mtime_ns if path.exists() else 0
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data))
    after = max(path.stat().st_mtime_ns, before + 5_000_000)  # a reload is triggered by a newer file
    os.utime(path, ns=(after, after))


def write_project(repo, values: dict | None = None) -> None:
    data = _nest(values or {})
    data["project"] = {"name": NAME, "repo": str(repo), **data.get("project", {})}
    _write(paths.project_config(NAME), data)


def write_global(values: dict) -> None:
    _write(paths.global_config(), _nest(values))


def start(runner=None) -> Supervisor:
    """`runner`: () -> a fake runner for each engine that joins; None = the one the project's settings ask for."""
    sup = Supervisor(gcfg=config_mod.load_global(), usage_fetch=lambda: None,
                     engine_factory=lambda cfg, budget: Engine(cfg, budget=budget, runner=runner and runner()))
    sup.refresh_projects()
    return sup


def turn(sup: Supervisor) -> None:
    """What one turn of `koi up` does before and while it schedules."""
    sup.refresh_projects()
    for engine in sup.engines.values():
        for step, _ in engine.tick_steps("before"):
            step()
    sup.schedule()
