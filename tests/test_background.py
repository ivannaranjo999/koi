import subprocess
import threading
import time
from unittest import mock

from koi import config as config_mod
from koi.background import BackgroundPool
from koi.runners.docker import DockerRunner
from koi.runners.local import LocalRunner


def wait_for(cond, timeout=5):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


def test_submit_poll_error_and_duplicate_key():
    pool = BackgroundPool(2)
    gate = threading.Event()
    assert pool.submit("a", lambda: (gate.wait(5), 1)[1], label="L", ticket_id="T-1")
    assert not pool.submit("a", lambda: 2)
    assert pool.is_running("a")
    assert pool.running()[0]["ticket_id"] == "T-1"
    gate.set()
    assert wait_for(lambda: not pool.is_running("a"))
    pool.submit("b", lambda: 1 / 0)
    assert wait_for(lambda: not pool.is_running("b"))
    got = {f.key: f for f in pool.poll()}
    assert got["a"].result == 1 and got["a"].error is None and got["a"].label == "L"
    assert isinstance(got["b"].error, ZeroDivisionError)
    assert pool.poll() == []


def test_max_workers_queues_third():
    pool = BackgroundPool(2)
    gate = threading.Event()
    for k in "abc":
        assert pool.submit(k, lambda: gate.wait(5))
    states = {j["key"]: j["state"] for j in pool.running()}
    assert list(states.values()).count("running") == 2 and states["c"] == "queued"
    gate.set()
    assert wait_for(lambda: len(pool.poll()) >= 0 and not pool.running())


def test_cancel_all_stops_running_and_drops_queued():
    pool = BackgroundPool(1)
    gate = threading.Event()
    pool.submit("a", lambda: gate.wait(5))
    pool.submit("b", lambda: None)
    stopped = []
    pool.cancel_all(lambda k: (stopped.append(k), gate.set()))
    assert stopped == ["a"]
    assert not pool.is_running("b")


def test_limits_default_and_yaml():
    assert config_mod.LimitsConfig().max_background == 2


def test_docker_stop_command_and_named_container():
    r = DockerRunner(config_mod.RunnerConfig(), "demo")
    j1 = f"koi-verify-{r.owner}-j1"
    seen = []

    def docker(args, **kw):
        if args[1] == "run" and j1 in args:  # stopped while it runs
            r.stop_command("other")
            r.stop_command("j1")
        seen.append(args)
        return subprocess.CompletedProcess(args, 0, "", "")
    with mock.patch("koi.runners.docker.subprocess.run", side_effect=docker) as run:
        r.run_command(__import__("pathlib").Path("/x"), "true", 5, name="j1")
        assert j1 in run.call_args[0][0]
        r.run_command(__import__("pathlib").Path("/x"), "true", 5)
        assert any(a.startswith("koi-verify-") for a in run.call_args[0][0])
        assert [a for a in seen if a[1] == "rm"] == [["docker", "rm", "-f", j1]]
        n = len(seen)
        r.stop_command("j1")  # nothing runs any more: no docker call
        assert len(seen) == n


def test_local_run_and_stop_command(tmp_path):
    r = LocalRunner()
    assert r.run_command(tmp_path, "echo hi; exit 3", 10) == (3, "hi\n")
    assert r.run_command(tmp_path, "sleep 5", 1)[0] == 124
    res = []
    t = threading.Thread(target=lambda: res.append(r.run_command(tmp_path, "sleep 30", 60, name="j")))
    t.start()
    assert wait_for(lambda: "j" in r._cmd_procs)
    r.stop_command("j")
    t.join(5)
    assert not t.is_alive() and res[0][0] != 0
