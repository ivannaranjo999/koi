"""koi restarts itself or stops while background commands run in containers (T-458)."""

import threading

import pytest

from conftest import FakeRunner, git, settle
from koi import runner_health
from koi.engine import Engine
from koi.runners import containers
from koi.store import Store
from koi.supervisor import RESTART_EXIT, Supervisor
from test_conflicts import _replace, _scenario, resolving_agent
from test_container_names import docker, name_of, runner, wait_for  # noqa: F401  (docker is a fixture)
from test_engine import FixedBudget, happy_agent, make_engine


class CommandsInDocker(FakeRunner):
    """Agents are played as usual; test commands go through the real DockerRunner on the fake docker."""

    def __init__(self, script, project):
        super().__init__(script)
        self.docker = runner(project)
        self.stopped = []

    def stop(self, handle):
        self.stopped.append(handle)

    def run_command(self, *a, **k):
        return self.docker.run_command(*a, **k)

    def stop_command(self, name):
        self.docker.stop_command(name)

    def stop_commands(self):
        self.docker.stop_commands()


def _merging(cfg, tmp_path, docker):
    cfg.git.verify_command = "make test"
    docker.slow.add("make test")
    e, t, remote = _scenario(cfg, tmp_path, resolving_agent(), {"app.py": _replace(1, "base\n")},
                             {"app.py": _replace(5, "feature\n")})
    e.runner = CommandsInDocker(resolving_agent(), cfg.name)
    assert e.merge(t) is False
    assert wait_for(lambda: docker.containers)
    return e, t, remote


def _next_process(cfg, docker, monkeypatch):
    monkeypatch.setattr(containers, "INSTANCE", "next")  # os.execv: same pid, new instance
    monkeypatch.setattr(containers, "_active", {})
    docker.slow.clear()
    return Engine(cfg, runner=CommandsInDocker(resolving_agent(), cfg.name), budget=FixedBudget(),
                  notifier=lambda *a, **k: None, store=Store(cfg.db_path))


def test_self_restart_stops_the_merge_tests_and_the_next_process_merges(cfg, tmp_path, docker, monkeypatch):
    e, t, remote = _merging(cfg, tmp_path, docker)
    name = name_of(e.runner.docker, f"merge-{t.id}")
    assert list(docker.containers) == [name]
    sup = Supervisor.solo(e)
    monkeypatch.setattr("koi.supervisor.signal.signal", lambda *a: None)
    monkeypatch.setattr(sup, "tick", lambda: setattr(sup, "restart_requested", True))
    assert sup.run_forever() == RESTART_EXIT
    assert docker.containers == {} and docker.removed()[0] == name
    assert e.runner.stopped == [] and e.board.get(t.id).status == "ready_to_merge"  # agent runs keep going
    e2 = _next_process(cfg, docker, monkeypatch)
    e2.merge(e2.board.get(t.id))
    settle(e2)
    assert e2.board.get(t.id).status == "done" and not runner_health.load_gate().get("closed")


def test_killed_koi_leaves_a_container_and_the_next_process_still_merges(cfg, tmp_path, docker, monkeypatch):
    e, t, remote = _merging(cfg, tmp_path, docker)  # no shutdown at all: the container keeps running
    before = git("rev-parse", "main", cwd=remote)
    name = name_of(e.runner.docker, f"merge-{t.id}")
    e2 = _next_process(cfg, docker, monkeypatch)
    e2.merge(e2.board.get(t.id))
    settle(e2)
    assert docker.removed() == [name] and docker.ran() == [name, name]
    assert e2.board.get(t.id).status == "done" and git("rev-parse", "main", cwd=remote) != before
    assert not runner_health.load_gate().get("closed")


@pytest.mark.parametrize("key,job", [("check:T-9", "check-T-9"), ("merge:T-9", "merge-T-9"), ("sweep:main", None)])
def test_stop_ends_checks_merges_and_sweeps(cfg, tmp_path, docker, key, job):
    e = make_engine(cfg, happy_agent)
    e.runner = r = CommandsInDocker(happy_agent, cfg.name)
    docker.slow.add("slow")
    ended = threading.Event()
    e.background.submit(key, lambda: (r.run_command(tmp_path, "slow", 60, name=job), ended.set()))
    assert wait_for(lambda: docker.containers)
    e.shutdown()
    assert ended.wait(5) and docker.containers == {}
