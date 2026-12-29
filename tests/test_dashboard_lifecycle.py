"""The dashboard follows koi, not Docker (T-249): no restart at boot, koi down stops it, old containers migrate."""

import time
import subprocess

from koi import cli, config as config_mod, dashboard
from koi.commands import daemon


def gcfg():
    return config_mod.GlobalConfig()


def test_run_args_never_restart_by_docker():
    a = dashboard.run_args(gcfg(), "c1", "/h", None, 1000, 1000)
    assert a[a.index("--restart") + 1] == "no"
    assert "unless-stopped" not in a
    assert not any("unless-stopped" in x or "always" == x for x in a)


def test_run_args_passes_the_host_timezone():
    a = dashboard.run_args(gcfg(), "c1", "/h", None, 1000, 1000, tz="Europe/Madrid")
    assert a[a.index("TZ=Europe/Madrid") - 1] == "-e"
    assert not any(x.startswith("TZ=") for x in dashboard.run_args(gcfg(), "c1", "/h", None, 1000, 1000))


def test_dashboard_shares_the_kai_volume():
    a = dashboard.run_args(gcfg(), "c1", "/h", None, 1000, 1000)
    assert a[a.index("koi-kai-run:/run/koi-kai") - 1] == "-v"
    assert "mkdir -p /run/koi-kai && chmod 1777 /run/koi-kai" in dashboard.DOCKERFILE


class Docker:
    """Fake `docker`: records calls; `policy` is what `inspect` reports for the restart policy."""

    def __init__(self, policy):
        self.policy = policy
        self.calls = []

    def __call__(self, *args, check=False):
        self.calls.append(args)
        out = self.policy if args[0] == "inspect" and "RestartPolicy" in " ".join(args) else ""
        return subprocess.CompletedProcess(args, 0, out, "")


def _same_container(monkeypatch):
    monkeypatch.setattr(dashboard, "code_hash", lambda: "c1")
    monkeypatch.setattr(dashboard, "image_code", lambda image: "c1")
    monkeypatch.setattr(dashboard, "container_info", lambda: ("c1", "off"))


def test_old_container_with_unless_stopped_is_updated_not_recreated(monkeypatch):
    _same_container(monkeypatch)
    docker = Docker("unless-stopped")
    monkeypatch.setattr(dashboard, "_docker", docker)
    dashboard.ensure(gcfg())
    assert ("update", "--restart", "no", dashboard.CONTAINER) in docker.calls
    assert not any(c[0] in ("run", "rm") for c in docker.calls)


def test_container_already_no_restart_is_left_alone(monkeypatch):
    _same_container(monkeypatch)
    docker = Docker("no")
    monkeypatch.setattr(dashboard, "_docker", docker)
    dashboard.ensure(gcfg())
    assert not any(c[0] == "update" for c in docker.calls)


def test_migration_failure_does_not_raise(monkeypatch):
    _same_container(monkeypatch)

    def docker(*args, check=False):
        if args[0] == "update":
            return subprocess.CompletedProcess(args, 1, "", "boom")
        return subprocess.CompletedProcess(args, 0, "unless-stopped", "")

    monkeypatch.setattr(dashboard, "_docker", docker)
    assert dashboard.ensure(gcfg()).startswith("http://localhost:")


def test_stopped_old_container_is_recreated_with_new_args(monkeypatch):
    monkeypatch.setattr(dashboard, "code_hash", lambda: "c1")
    monkeypatch.setattr(dashboard, "image_code", lambda image: "c1")
    monkeypatch.setattr(dashboard, "container_info", lambda: None)
    docker = Docker("unless-stopped")
    monkeypatch.setattr(dashboard, "_docker", docker)
    dashboard.ensure(gcfg())
    run = next(c for c in docker.calls if c[0] == "run")
    assert run[run.index("--restart") + 1] == "no"


def _fake_down(monkeypatch, pids, docker=None):
    """`_pid_alive` returns the values in `pids` in turn (last one repeats); records dashboard.stop calls."""
    seq = list(pids)
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: seq.pop(0) if len(seq) > 1 else seq[0])
    monkeypatch.setattr(cli.os, "kill", lambda pid, sig: None)
    monkeypatch.setattr(time, "sleep", lambda s: None)
    stops = []
    if docker is None:
        monkeypatch.setattr(dashboard, "stop", lambda: stops.append(1) or True)
    else:
        monkeypatch.setattr(dashboard, "_docker", docker)
    return stops


def test_down_stops_dashboard_when_koi_runs(monkeypatch, capsys):
    stops = _fake_down(monkeypatch, [123, None])
    assert daemon.cmd_down(None) == 0
    assert stops == [1]
    assert "koi stopped" in capsys.readouterr().out


def test_down_stops_dashboard_when_koi_not_running(monkeypatch, capsys):
    stops = _fake_down(monkeypatch, [None])
    assert daemon.cmd_down(None) == 0
    assert stops == [1]
    assert "koi is not running" in capsys.readouterr().out


def test_down_docker_error_keeps_exit_code(monkeypatch, capsys):
    def no_docker(*a, check=False):
        raise FileNotFoundError("docker")

    _fake_down(monkeypatch, [None], docker=no_docker)
    assert daemon.cmd_down(None) == 0
    assert "dashboard not stopped" in capsys.readouterr().err


def test_down_with_docker_error_when_koi_runs_still_exits_zero(monkeypatch):
    def no_docker(*a, check=False):
        raise OSError("no docker")

    _fake_down(monkeypatch, [123, None], docker=no_docker)
    assert daemon.cmd_down(None) == 0


def _kai_docker(monkeypatch, reply):
    from koi.kai import container

    calls = []

    def docker(*args, env=None):
        calls.append(args)
        if isinstance(reply, Exception):
            raise reply
        return subprocess.CompletedProcess(args, 0, reply, "")

    monkeypatch.setattr(container, "_docker", docker)
    return calls


def test_down_stops_kai_in_every_branch(monkeypatch, capsys):
    # not running, stopped (again at the end: koi may have started kAI while stopping), still stopping
    for pids, code, stops in (([None], 0, 1), ([123, None], 0, 2), ([123], 1, 1)):
        _fake_down(monkeypatch, pids)
        calls = _kai_docker(monkeypatch, "koi-kai\n")
        assert daemon.cmd_down(None) == code
        assert calls == [("rm", "-f", "koi-kai")] * stops
        assert "kAI stopped" in capsys.readouterr().out


def test_down_is_quiet_about_kai_without_docker_or_container(monkeypatch, capsys):
    for reply in (FileNotFoundError("docker"), ""):  # new docker versions exit 0 when there is no container
        _fake_down(monkeypatch, [None])
        _kai_docker(monkeypatch, reply)
        assert daemon.cmd_down(None) == 0
        out = capsys.readouterr()
        assert "kAI" not in out.out + out.err
