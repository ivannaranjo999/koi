from __future__ import annotations

import datetime as dt
import subprocess
from types import SimpleNamespace

import pytest

from koi import runner_health as rh
from koi.config import RunnerConfig
from koi.runners.docker import DockerRunner

VETH = ("docker: Error response from daemon: failed to set up container networking: "
        "failed to create veth pair interfaces: operation not supported")


@pytest.mark.parametrize("text,kind", [
    (VETH, "network"),
    ("Cannot connect to the Docker daemon at unix:///var/run/docker.sock. Is the docker daemon running?", "daemon_down"),
    ("Unable to find image 'x:1' locally", "image_missing"),
    ("write: no space left on device", "no_space"),
    ("permission denied while trying to connect to /var/run/docker.sock", "permission"),
    ("failed to write cgroup.procs", "cgroup"),
    ("OCI runtime create failed: boom", "runtime"),
    ("Error response from daemon: something odd", "runtime"),
])
def test_classify(text, kind):
    p = rh.classify(text)
    assert p and p.kind == kind and p.hint and len(p.reason) <= 160


@pytest.mark.parametrize("text", ["invalid reference format", "", "   "])
def test_classify_none(text):
    assert rh.classify(text) is None


def test_kernel_mismatch(tmp_path):
    (tmp_path / "7.3.9").mkdir()
    assert "reboot" in rh.kernel_mismatch("7.3.8", tmp_path)
    (tmp_path / "7.3.8").mkdir()
    assert rh.kernel_mismatch("7.3.8", tmp_path) is None
    assert rh.kernel_mismatch("7.3.8", tmp_path / "none") is None


def test_hint_network_kernel(monkeypatch):
    p = rh.classify(VETH)
    monkeypatch.setattr(rh, "kernel_mismatch", lambda: "x")
    assert "reboot the machine" in rh.hint_for(p)
    monkeypatch.setattr(rh, "kernel_mismatch", lambda: None)
    assert rh.hint_for(p) == p.hint


def test_probe():
    ok = lambda cmd, **kw: SimpleNamespace(returncode=0, stdout="", stderr="")
    assert rh.probe("img", run=ok) == (True, "ok")
    bad = lambda cmd, **kw: SimpleNamespace(returncode=125, stdout="", stderr=VETH)
    good, why = rh.probe("img", run=bad)
    assert not good and "veth" in why
    calls = []

    def slow(cmd, **kw):
        calls.append(cmd)
        if cmd[1] == "run":
            raise subprocess.TimeoutExpired(cmd, 1)
        return SimpleNamespace(returncode=0, stdout="", stderr="")
    good, why = rh.probe("img", run=slow)
    assert not good and any(c[:3] == ["docker", "rm", "-f"] for c in calls)

    def missing(cmd, **kw):
        raise FileNotFoundError("docker")
    assert rh.probe("img", run=missing)[0] is False


def test_cleanup_failed():
    listing = "\n".join([
        "koi-run-1 created", "koi-run-2 exited", "koi-run-3 running", "koi-verify-1 exited", "koi-verify-2 running",
        "koi-probe-1 created", "koi-probe-2 exited", "other created", "other exited"])
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        return SimpleNamespace(returncode=0, stdout=listing if cmd[1] == "ps" else "", stderr="")
    removed = rh.cleanup_failed(run=run)
    assert removed == ["koi-run-1", "koi-verify-1", "koi-probe-1", "koi-probe-2"]
    assert rh.cleanup_failed(run=lambda *a, **k: (_ for _ in ()).throw(FileNotFoundError())) == []


def test_gate():
    now = dt.datetime(2026, 12, 18, 10, 0)
    assert rh.load_gate() == {"closed": False}
    assert rh.open_gate() is False
    p = rh.classify(VETH)
    assert rh.close_gate(p, now) is True
    assert rh.close_gate(p, now) is False
    st = rh.load_gate()
    assert st["closed"] and st["kind"] == "network" and st["failures"] == 0
    assert not rh.probe_due(st, now) and rh.probe_due(st, now + dt.timedelta(minutes=1))
    gaps = []
    t = now
    for _ in range(7):
        rh.note_probe_failed(st, t)
        gaps.append((dt.datetime.fromisoformat(st["next_probe"]) - t).seconds // 60)
    assert gaps == [2, 4, 8, 15, 15, 15, 15]
    assert rh.load_gate()["failures"] == 7
    assert rh.open_gate() is True and rh.load_gate()["closed"] is False
    rh.paths.runner_gate_json().write_text("{corrupt")
    assert rh.load_gate()["closed"] is False


def test_docker_start_failure(tmp_path, monkeypatch):
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        return SimpleNamespace(returncode=125 if cmd[1] == "run" else 0, stdout="", stderr=stderr[0])
    monkeypatch.setattr("subprocess.run", run)
    spec = SimpleNamespace(run_id="r1", ticket_id="T-1", workdir=tmp_path, env={}, secret_env=[], auth_files=[], mounts=[], package_cache=None)
    monkeypatch.setattr("koi.runners.docker.write_script", lambda *a, **kw: None)
    r = DockerRunner(RunnerConfig())
    stderr = [VETH]
    with pytest.raises(rh.InfraError) as e:
        r.start(spec)
    assert e.value.problem.kind == "network"
    assert any(c[:4] == ["docker", "rm", "-f", f"koi-run-{r.owner}-r1"] for c in calls)
    stderr[0] = "invalid reference format"
    with pytest.raises(RuntimeError) as e2:
        r.start(spec)
    assert not isinstance(e2.value, rh.InfraError)
