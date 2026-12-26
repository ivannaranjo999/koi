"""T-524: CPU and memory of the running agent containers, from `docker stats` to the run view."""

import datetime as dt
import json
import subprocess
import threading
import types

import pytest

from koi import config as config_mod
from koi import paths, run_load
from koi.runners import containers
from koi.store import Store
from koi.web import api_activity

from test_supervisor_web import home, make_repo, supervisor  # noqa: F401 (home is a fixture)

GIB = 1024**3
A, B = "koi-run-demo-1", "koi-run-demo-2"


@pytest.mark.parametrize("text, want", [("103.5%", 103.5), ("0.00%", 0.0), ("--", None), ("", None), ("x%", None)])
def test_parse_percent(text, want):
    assert containers.parse_percent(text) == want


@pytest.mark.parametrize("text, want", [
    ("1.5GiB", 1.5 * GIB), (" 4GiB ", 4 * GIB), ("20MiB", 20 * 1024**2), ("3KiB", 3072), ("5kB", 5000), ("5MB", 5_000_000),
    ("1.2GB", 1_200_000_000), ("0B", 0), ("1TiB", 1024 * GIB), ("--", None), ("", None), ("12", None), ("3 apples", None)])
def test_parse_size(text, want):
    assert containers.parse_size(text) == want


def test_parse_stats_skips_other_lines_and_keeps_unreadable_values_as_none():
    assert containers.parse_stats(f"warning\n{A}\t50%\t1GiB / 4GiB\n{B}\t--\t-- / --\n") == {
        A: {"cpu": 50.0, "memory": GIB, "limit": 4 * GIB}, B: {"cpu": None, "memory": None, "limit": None}}


class Docker:
    """`subprocess.run` of a machine where only the containers `alive` exist."""

    def __init__(self, *alive):
        self.alive, self.calls = alive, []

    def __call__(self, args, **kw):
        assert args[0] == "docker" and kw["timeout"]
        self.calls.append(args[1:])
        if args[1] == "ps":
            return subprocess.CompletedProcess(args, 0, "\n".join((*self.alive, "koi-run-other-9")), "")
        names = args[5:]
        if set(names) - set(self.alive):
            return subprocess.CompletedProcess(args, 1, "", "No such container")
        return subprocess.CompletedProcess(args, 0, "".join(f"{n}\t103.4%\t1.2GiB / 4GiB\n" for n in names), "")

    def asked(self):
        return [c[4:] for c in self.calls if c[0] == "stats"]


def patch(monkeypatch, fake):
    monkeypatch.setattr(containers.subprocess, "run", fake)
    return fake


def test_a_container_that_is_gone_does_not_lose_the_others(monkeypatch):
    docker = patch(monkeypatch, Docker(A))
    assert list(containers.stats([A, B])) == [A]
    assert docker.asked() == [[A, B], [A]]  # never the other project's container
    docker = patch(monkeypatch, Docker())
    assert containers.stats([A, B]) == {} and containers.stats([A]) is None and containers.stats([]) == {}
    assert docker.asked() == [[A, B], [A]]


@pytest.mark.parametrize("error", [FileNotFoundError("docker"), subprocess.TimeoutExpired("docker", 20)])
def test_no_answer_of_docker_is_none(monkeypatch, error):
    calls = []

    def fail(args, **kw):
        calls.append(args)
        raise error
    patch(monkeypatch, fail)
    assert containers.stats([A, B]) is None
    assert len(calls) == 1  # a Docker that hangs is not asked again


def test_a_hanging_docker_never_delays_and_gets_one_process(monkeypatch):
    go, calls = threading.Event(), []

    def hang(args, **kw):
        calls.append(args)
        go.wait(10)
        return subprocess.CompletedProcess(args, 0, f"{A}\t10%\t1GiB / 4GiB\n", "")
    patch(monkeypatch, hang)
    scan = run_load.LoadScan()
    try:
        for _ in range(3):
            scan._last = None  # the interval is over
            scan.refresh([("demo", 1, A)])
            assert scan._thread.is_alive() and scan.state() == {}
    finally:
        go.set()
    scan._thread.join(5)
    assert len(calls) == 1
    assert scan.state()["run_load"]["projects"] == {"demo": {"1": {"cpu": 10.0, "memory": GIB, "limit": 4 * GIB}}}


def test_scan_interval_ended_runs_and_a_failed_scan(monkeypatch):
    docker = patch(monkeypatch, Docker(A, B))
    scan = run_load.LoadScan()
    scan.refresh([])
    assert docker.calls == [] and scan._thread is None  # no agent runs: Docker is not asked
    both = [("demo", 1, A), ("other", 1, B)]
    scan.refresh(both)
    scan._thread.join(5)
    first = scan.state()
    assert set(first["run_load"]["projects"]) == {"demo", "other"}
    scan.refresh(both)
    assert len(docker.calls) == 1  # younger than SCAN_SECONDS
    scan.refresh(both[:1])
    assert set(scan.state()["run_load"]["projects"]) == {"demo"}  # the other run ended

    def broken(*a, **k):
        raise ValueError("no text")
    patch(monkeypatch, broken)
    scan._last -= run_load.SCAN_SECONDS
    scan.refresh(both)
    scan._thread.join(5)
    assert scan.state() == first  # keeps its old time, so it gets stale
    scan.refresh([])
    assert scan.state() == {}


@pytest.mark.parametrize("load, want", [
    ({"cpu": 103.4, "memory": 1.2 * GIB, "limit": 4 * GIB}, "CPU 103% · 1.2 of 4 GiB"),
    ({"cpu": 0.0, "memory": 200 * 1024**2, "limit": 512 * 1024**2}, "CPU 0% · 200 of 512 MiB"),
    ({"cpu": 7.0, "memory": 0, "limit": 0}, "CPU 7%"), ({"cpu": None, "memory": GIB, "limit": 2 * GIB}, "1 of 2 GiB"),
    ({}, "")])
def test_words(load, want):
    assert run_load.words(load) == want


def reading(seconds_ago=0, project="demo", run_id=1):
    at = dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=seconds_ago)
    return {"run_load": {"at": at.isoformat(), "projects": {
        project: {str(run_id): {"cpu": 103.4, "memory": int(1.2 * GIB), "limit": 4 * GIB}}}}}


def test_text_needs_a_fresh_reading_of_this_run():
    assert run_load.text(reading(50), "demo", 1) == "CPU 103% · 1.2 of 4 GiB"
    for state in (reading(70), {}, {"run_load": None}, {"run_load": {"at": "x"}}, reading(run_id=2), reading(project="b")):
        assert run_load.text(state, "demo", 1) == ""


def engine(kind="docker", closed=False, runs=((1, A), (2, None), (3, "4711"))):
    store = types.SimpleNamespace(active_runs=lambda: [{"id": i, "handle": h} for i, h in runs])
    return types.SimpleNamespace(runner=types.SimpleNamespace(kind=kind), store=store, _runner_gate_closed=lambda: closed)


def test_only_the_containers_of_active_docker_runs_are_asked_for(home):  # noqa: F811
    sup, _ = supervisor()

    def broken():
        raise OSError("no database")
    bad = engine()
    bad.store.active_runs = broken
    sup.engines = {"bad": bad, "demo": engine(), "local": engine(kind="local"), "closed": engine(closed=True)}
    assert sup.container_runs() == [("demo", 1, A)]


def test_a_tick_writes_the_load_and_the_run_view_shows_it(home, tmp_path, monkeypatch):  # noqa: F811
    from koi import projects

    projects.init_project(make_repo(tmp_path, "webby"), "webby")
    cfg = config_mod.load("webby")
    store = Store(cfg.db_path)
    rid = store.add_run("T-1", "builder", "opus")
    workdir = cfg.runs_dir / f"{rid:05d}-T-1-builder"
    (workdir / "out").mkdir(parents=True)
    store.update_run(rid, workdir=str(workdir), handle=A)
    sup, _ = supervisor()
    monkeypatch.setattr(sup, "refresh_projects", lambda: None)
    monkeypatch.setattr(sup, "tick_engines", lambda: None)
    docker = patch(monkeypatch, Docker(A))
    monkeypatch.setattr(sup, "container_runs", lambda: run_load.in_containers("webby", store.active_runs()))
    sup.tick()
    sup.load._thread.join(5)
    sup.tick()
    assert docker.asked() == [[A]]
    state = json.loads(paths.state_json().read_text())
    assert state["run_load"]["projects"]["webby"][str(rid)]["cpu"] == 103.4
    assert api_activity.run_feed("webby", rid)["load"] == "CPU 103% · 1.2 of 4 GiB"
    state["run_load"] = reading(120, "webby", rid)["run_load"]
    paths.state_json().write_text(json.dumps(state))
    assert "load" not in api_activity.run_feed("webby", rid)
    state["run_load"] = reading(0, "webby", rid)["run_load"]
    paths.state_json().write_text(json.dumps(state))
    store.update_run(rid, status="finished")
    assert "load" not in api_activity.run_feed("webby", rid)  # the reading is fresh, but the run ended
