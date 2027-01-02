"""Leftover containers, name conflicts and restarts (T-458), with a stateful fake `docker`."""

import itertools
import os
import subprocess
import threading
import time
from types import SimpleNamespace

import pytest

from koi import run_load, runner_health, runners
from koi.config import RunnerConfig
from koi.runners import containers
from koi.runners.docker import DockerRunner
from koi.runners.local import LocalRunner

VETH = "docker: Error response from daemon: failed to set up container networking: veth"


class FakeDocker:
    """Knows names, labels and states like dockerd; a command in `slow` runs until its container is removed."""

    def __init__(self):
        self.containers, self.calls, self.broken, self.slow, self.output = {}, [], "", set(), "ok\n"
        self.lock, self._ids = threading.Lock(), itertools.count(1)

    def add(self, name, state="running", **labels):
        gone = threading.Event()
        self.containers[name] = {"state": state, "labels": {f"koi.{k}": v for k, v in labels.items()}, "gone": gone}
        return gone

    def ran(self):
        return [c[c.index("--name") + 1] for c in self.calls if c[1] == "run"]

    def removed(self):
        return [c[3] for c in self.calls if c[1] == "rm"]

    def __call__(self, args, **kw):
        assert args[0] == "docker", args
        self.calls.append(list(args))
        return getattr(self, "_" + args[1])(args)

    def _out(self, args, code=0, out="", err=""):
        return subprocess.CompletedProcess(args, code, out, err)

    def _run(self, args):
        if self.broken:
            return self._out(args, 125, err=self.broken)
        name = args[args.index("--name") + 1]
        with self.lock:
            if name in self.containers:
                return self._out(args, 125, err="docker: Error response from daemon: Conflict. The container name "
                                 f'"/{name}" is already in use by container "abc". You have to remove (or rename) it.')
            gone = self.add(name)
            pairs = [args[i + 1].split("=", 1) for i, a in enumerate(args) if a == "--label"]
            self.containers[name]["labels"] = dict(pairs)
        if "-d" in args:
            return self._out(args, out="id\n")
        if args[-1].splitlines()[-1] in self.slow:  # the command, after the CPU limit exports
            assert gone.wait(20), "nobody stopped the command"
            return self._out(args, 137)
        with self.lock:
            self.containers.pop(name, None)
        return self._out(args, out=self.output)

    def _ps(self, args):
        want = [a.removeprefix("label=").split("=", 1) for a in args if a.startswith("label=")]
        with self.lock:  # another thread may add its container right now
            found = [(n, c) for n, c in self.containers.items() if all(c["labels"].get(k) == v for k, v in want)]
        rows = ["\t".join([n, c["state"], c["labels"].get("koi.instance", ""), c["labels"].get("koi.process", "")])
                for n, c in found]
        return self._out(args, out="\n".join(rows))

    def _rm(self, args):
        with self.lock:
            c = self.containers.pop(args[3], None)
        if c is None:
            return self._out(args, 1, err="No such container")
        c["gone"].set()
        return self._out(args)


@pytest.fixture
def docker(monkeypatch):
    fake = FakeDocker()
    monkeypatch.setattr("koi.runners.docker.subprocess", SimpleNamespace(
        run=fake, TimeoutExpired=subprocess.TimeoutExpired))
    monkeypatch.setattr("koi.runners.containers.subprocess", SimpleNamespace(
        run=fake, SubprocessError=subprocess.SubprocessError))
    return fake


def runner(project="demo"):
    return DockerRunner(RunnerConfig(), project)


def name_of(r, job="merge-T-457"):
    return f"koi-verify-{r.owner}-{job}"


def wait_for(cond):
    end = time.monotonic() + 5
    while not cond() and time.monotonic() < end:
        time.sleep(0.005)
    return cond()


def in_thread(r, path, cmd="slow", name="merge-T-457"):
    res = []
    t = threading.Thread(target=lambda: res.append(r.run_command(path, cmd, 60, name=name)), daemon=True)
    t.start()
    return t, res


def dead_pid():
    p = subprocess.Popen(["true"])
    p.wait()
    return str(p.pid)


LONG = "first" + "x" * 7000 + "last"


@pytest.mark.parametrize("taken", [False, True])
def test_docker_keeps_the_end_of_the_output_or_as_much_as_asked(docker, tmp_path, taken):
    docker.output, r = LONG, runner()
    for keep, want in (({}, LONG[-runners.OUTPUT_TAIL:]), ({"keep": 2_000_000}, LONG)):
        if taken:  # another koi's container has the name: the second try keeps as much
            docker.add(name_of(r), owner="other")
        assert r.run_command(tmp_path, "true", 5, name="merge-T-457", **keep) == (0, want)
    assert len(docker.ran()) == (4 if taken else 2)


def test_local_keeps_the_end_of_the_output_or_as_much_as_asked(tmp_path):
    command = "printf first; printf 'x%.0s' {1..7000}; printf last"
    assert LocalRunner().run_command(tmp_path, command, 10) == (0, LONG[-runners.OUTPUT_TAIL:])
    assert LocalRunner().run_command(tmp_path, command, 10, keep=2_000_000) == (0, LONG)


@pytest.mark.parametrize("pid", ["same", "dead"])
def test_leftover_of_an_earlier_process_is_removed_first(docker, tmp_path, pid):
    r = runner()
    docker.add(name_of(r), owner=r.owner, job="merge-T-457", instance="old",
               process=str(os.getpid()) if pid == "same" else dead_pid())  # self-restart keeps the pid
    assert r.run_command(tmp_path, "true", 5, name="merge-T-457") == (0, "ok\n")
    assert docker.removed() == [name_of(r)] and docker.ran() == [name_of(r)]


def test_containers_of_others_stay(docker, tmp_path):
    r, other = runner(), runner("other")
    keep = {
        name_of(other): dict(owner=other.owner, job="merge-T-457"),
        name_of(r, "merge-T-4"): dict(owner=r.owner, job="merge-T-4"),
        "postgres": {},
    }
    for name, labels in keep.items():
        docker.add(name, instance="old", process=dead_pid(), **labels)
    assert r.run_command(tmp_path, "true", 5, name="merge-T-457")[0] == 0
    assert docker.removed() == [] and set(docker.containers) == set(keep)


def test_conflict_is_retried_and_never_an_infra_problem(docker, tmp_path):
    r = runner()
    docker.add(name_of(r))  # no labels: not provably ours, so it stays and the job gets another name
    code, out = r.run_command(tmp_path, "true", 5, name="merge-T-457")
    assert (code, out) == (0, "ok\n") and docker.removed() == []
    first, second = docker.ran()
    assert first == name_of(r) and second.startswith(first + "-")


def test_job_of_another_live_koi_process_stays(docker, tmp_path):
    r = runner()
    docker.add(name_of(r), owner=r.owner, job="merge-T-457", instance="x", process=str(os.getppid()))
    assert r.run_command(tmp_path, "true", 5, name="merge-T-457")[0] == 0
    assert docker.removed() == [] and len(docker.ran()) == 2


def test_conflict_text_is_not_a_docker_problem():
    text = ('docker: Error response from daemon: Conflict. The container name "/koi-verify-merge-T-457" is already '
            'in use by container "abc".')
    assert runner_health.classify(text) is None and runner_health.infra_result(125, text) is None
    assert runner_health.infra_result(125, VETH).kind == "network"


def test_real_docker_failure_is_still_reported_and_not_retried(docker, tmp_path):
    docker.broken = VETH
    code, out = runner().run_command(tmp_path, "true", 5, name="merge-T-457")
    assert runner_health.infra_result(code, out).kind == "network" and len(docker.ran()) == 1


def test_two_projects_and_two_installs_with_the_same_ticket(docker, tmp_path, monkeypatch):
    a, b = runner("a"), runner("b")
    docker.slow.add("slow")
    ta, _ = in_thread(a, tmp_path)
    assert wait_for(lambda: name_of(a) in docker.containers)
    assert b.run_command(tmp_path, "true", 5, name="merge-T-457")[0] == 0
    b.stop_commands()
    assert ta.is_alive() and docker.removed() == []
    a.stop_command("merge-T-457")
    ta.join(5)
    assert not ta.is_alive()
    monkeypatch.setenv("KOI_HOME", str(tmp_path / "second"))
    assert runner("a").owner != a.owner
    assert runner("x y").owner != runner("x-y").owner


def test_same_job_running_in_this_process_is_not_removed(docker, tmp_path):
    docker.slow.add("slow")
    r = runner()
    t, _ = in_thread(r, tmp_path)
    assert wait_for(lambda: docker.containers)
    assert r.run_command(tmp_path, "true", 5, name="merge-T-457")[0] == 0
    assert t.is_alive() and docker.removed() == []
    r.stop_commands()
    t.join(5)
    assert not t.is_alive()


def test_stop_commands_stops_named_and_unnamed_but_no_agent_run(docker, tmp_path):
    docker.slow.add("slow")
    r = runner()
    docker.add(f"koi-run-{r.owner}-7", owner=r.owner, job="run-7", instance=containers.INSTANCE, process=str(os.getpid()))
    t1, _ = in_thread(r, tmp_path)
    t2, _ = in_thread(r, tmp_path, name=None)
    assert wait_for(lambda: len(docker.containers) == 3)
    r.stop_commands()
    t1.join(5), t2.join(5)
    assert not t1.is_alive() and not t2.is_alive()
    assert list(docker.containers) == [f"koi-run-{r.owner}-7"]
    assert r.run_command(tmp_path, "true", 5) == (137, "koi is stopping") and len(docker.ran()) == 2


def _spec(tmp_path):
    return SimpleNamespace(run_id=7, ticket_id="T-1", workdir=tmp_path, env={}, secret_env=[], auth_files=[], mounts=[], package_cache=None)


def test_agent_runs_of_two_projects_do_not_collide(docker, tmp_path, monkeypatch):
    monkeypatch.setattr("koi.runners.docker.write_script", lambda *a, **k: None)
    a, b = runner("a").start(_spec(tmp_path)), runner("b").start(_spec(tmp_path))
    assert a != b and a.startswith("koi-run-") and set(docker.containers) == {a, b} and docker.removed() == []


def test_a_started_run_is_found_by_every_reader_of_run_containers(docker, tmp_path, monkeypatch):
    monkeypatch.setattr("koi.runners.docker.write_script", lambda *a, **k: None)
    handle = runner().start(_spec(tmp_path))
    assert run_load.in_containers("demo", [{"id": 7, "handle": handle}, {"id": 8, "handle": "4711"}]) == [
        ("demo", 7, handle)]
    assert handle.startswith(runner_health.PREFIXES)
    key, value = containers.RUN_LABEL.split("=")  # what the load scan filters `docker ps` by
    assert docker.containers[handle]["labels"][key] == value


@pytest.mark.parametrize("state", ["running", "exited"])
def test_agent_run_conflict_never_kills_a_running_agent(docker, tmp_path, monkeypatch, state):
    monkeypatch.setattr("koi.runners.docker.write_script", lambda *a, **k: None)
    r = runner()
    name = f"koi-run-{r.owner}-7"
    docker.add(name, state, owner=r.owner, job="run-7", instance="old", process="1")
    handle = r.start(_spec(tmp_path))
    assert handle != name and handle in docker.containers
    assert (name in docker.containers) is (state == "running")


def test_make_scopes_the_runner_to_the_project(cfg):
    cfg.runner.kind = "docker"
    assert runners.make(cfg).owner == containers.owner(cfg.name)


def test_local_stop_commands_is_per_project(tmp_path):
    a, b = LocalRunner(), LocalRunner()
    ta, ra = in_thread(a, tmp_path, "sleep 30")
    tb, _ = in_thread(b, tmp_path, "sleep 30")
    assert wait_for(lambda: a._cmd_procs and b._cmd_procs)
    a.stop_commands()
    ta.join(5)
    assert ra and ra[0][0] != 0 and tb.is_alive()
    assert a.run_command(tmp_path, "true", 5) == (137, "koi is stopping")
    b.stop_commands()
    tb.join(5)
    assert not tb.is_alive()
