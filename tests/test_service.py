import subprocess
import sys

import pytest

from koi import cli, service


class Rec:
    def __init__(self, rc=0, out="active\n"):
        self.calls, self.rc, self.out = [], rc, out

    def __call__(self, cmd, **kw):
        self.calls.append(cmd[2:])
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
    assert run.calls == [["daemon-reload"], ["enable", "--now", "koi.service"]]
    assert service.install(run=Rec()) == 0  # idempotent


def test_install_no_start_and_manual_running(env):
    run = Rec()
    service.install(start=False, run=run)
    assert run.calls[-1] == ["enable", "koi.service"]
    run = Rec()
    service.install(run=run, running_pid=123)
    assert run.calls[-1] == ["enable", "koi.service"]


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
    assert service.status(run=Rec(out="active\n")) == 0
    assert service.status(run=Rec(rc=3, out="inactive\n")) == 1
    assert "journalctl" in capsys.readouterr().out


def test_cli_wiring(monkeypatch):
    seen = []
    monkeypatch.setattr(service, "install", lambda **kw: seen.append(kw) or 0)
    monkeypatch.setattr(service, "uninstall", lambda: seen.append("u") or 0)
    monkeypatch.setattr(service, "status", lambda: seen.append("s") or 3)
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    assert cli.main(["service", "install", "--no-start"]) == 0
    assert seen[0] == {"start": False, "running_pid": None}
    assert cli.main(["service", "uninstall"]) == 0
    assert cli.main(["service", "status"]) == 3
