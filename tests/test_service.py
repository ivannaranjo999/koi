import json
import subprocess
import sys

import pytest

from koi import cli, service


class Rec:
    def __init__(self, rc=0, out="active\n", active="inactive\n"):
        self.active = active
        self.calls, self.rc, self.out = [], rc, out

    def __call__(self, cmd, **kw):
        self.calls.append(cmd[2:])
        if cmd[2] == "is-active":
            return subprocess.CompletedProcess(cmd, 0, self.active, "")
        return subprocess.CompletedProcess(cmd, self.rc, self.out, "")


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setattr(service.sys, "platform", "linux")
    monkeypatch.setattr(service.shutil, "which", lambda n: "/usr/bin/systemctl")
    return tmp_path


def test_render_unit(monkeypatch):
    monkeypatch.delenv("KOI_HOME", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-secret")
    t = service.render_unit(python="/my env/py", path="/a:/b", koi_home=None)
    assert 'ExecStart="/my env/py" -m koi up' in t
    assert "Environment=PATH=/a:/b" in t
    assert "KOI_HOME" not in t and "sk-secret" not in t
    assert "WantedBy=default.target" in t
    assert "Environment=KOI_HOME=/k" in service.render_unit(koi_home="/k")
    assert "50%%" in service.render_unit(path="50%")


def test_install_writes_and_enables(env):
    run = Rec()
    assert service.install(run=run) == 0
    p = env / "systemd/user/koi.service"
    assert f"{sys.executable} -m koi up" in p.read_text()
    assert run.calls == [["daemon-reload"], ["is-active", "koi.service"], ["enable", "--now", "koi.service"]]
    assert service.install(run=Rec()) == 0  # idempotent


def test_reinstall_while_service_active_restarts(env, capsys):
    service.install(run=Rec())
    run = Rec(active="active\n")
    # the pid file holds the service's own pid: not a manual run
    assert service.install(run=run, running_pid=123) == 0
    assert run.calls[-2:] == [["enable", "koi.service"], ["restart", "koi.service"]]
    out = capsys.readouterr().out
    assert "by hand" not in out and "restarted" in out
    run = Rec(active="active\n")
    assert service.install(start=False, run=run) == 0
    assert run.calls[-1] == ["enable", "koi.service"]
    assert "systemctl --user restart koi" in capsys.readouterr().out


def test_install_no_start_and_manual_running(env):
    run = Rec()
    service.install(start=False, run=run)
    assert run.calls[-1] == ["enable", "koi.service"]
    run = Rec()
    service.install(run=run, running_pid=123)
    assert run.calls[-1] == ["enable", "koi.service"]
    assert "restart" not in [c[0] for c in run.calls]


def test_install_refuses(env, monkeypatch):
    monkeypatch.setattr(service.shutil, "which", lambda n: None)
    run = Rec()
    assert service.install(run=run) == 1
    assert not (env / "systemd").exists() and not run.calls
    monkeypatch.setattr(service.sys, "platform", "darwin")
    assert service.install(run=run) == 1 and not (env / "systemd").exists()


def test_uninstall(env):
    assert service.uninstall(run=Rec()) == 0  # not installed
    service.install(run=Rec())
    run = Rec()
    assert service.uninstall(run=run) == 0
    assert not (env / "systemd/user/koi.service").exists()
    assert run.calls == [["disable", "--now", "koi.service"], ["daemon-reload"]]


def test_status(env, capsys):
    assert service.status(run=Rec()) == 1  # not installed
    service.install(run=Rec())
    assert service.status(run=Rec(active="active\n")) == 0
    assert service.status(run=Rec(rc=3, active="inactive\n")) == 1
    assert "journalctl" in capsys.readouterr().out


def test_status_as_data(env, capsys):
    assert service.status("json", run=Rec()) == 1
    unit = str(env / "systemd/user/koi.service")
    assert json.loads(capsys.readouterr().out) == {"installed": False, "unit": unit, "enabled": None, "active": None}
    service.install(run=Rec())
    capsys.readouterr()
    assert service.status("json", run=Rec(out="enabled\n", active="active\n")) == 0
    assert json.loads(capsys.readouterr().out) == {"installed": True, "unit": unit, "enabled": "enabled", "active": "active"}


def test_cli_wiring(monkeypatch):
    seen = []
    monkeypatch.setattr(service, "install", lambda **kw: seen.append(kw) or 0)
    monkeypatch.setattr(service, "uninstall", lambda: seen.append("u") or 0)
    monkeypatch.setattr(service, "status", lambda fmt: seen.append("s") or 3)
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    assert cli.main(["create", "service", "--no-start"]) == 0
    assert seen[0] == {"start": False, "running_pid": None}
    assert cli.main(["delete", "service"]) == 0
    assert cli.main(["get", "service"]) == 3
