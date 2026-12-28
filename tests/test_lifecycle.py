import json
import subprocess
from pathlib import Path

import pytest

from koi import agent_images, cli, config as config_mod, lifecycle, supervisor
from koi.runners import docker as docker_runner


class FakeRun:
    """Records argv; answers by the first matching prefix in `replies` (rc, stdout)."""

    def __init__(self, replies=None):
        self.calls, self.replies = [], replies or {}

    def __call__(self, argv, **kw):
        self.calls.append(list(argv))
        for prefix, (rc, out) in self.replies.items():
            if " ".join(argv).startswith(prefix):
                return subprocess.CompletedProcess(argv, rc, out, "")
        return subprocess.CompletedProcess(argv, 0, "", "")

    def joined(self):
        return [" ".join(c) for c in self.calls]


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "koihome"
    h.mkdir()
    monkeypatch.setenv("KOI_HOME", str(h))
    return h


def install(home, method="uv", **extra):
    data = {"method": method, "source": "https://example.invalid/koi", "version": "0.1.0",
            "bin": str(home.parent / "bin" / "koi"), "installed": "2026-12-01", **extra}
    lifecycle.write_install(data, home)
    return data


# ------------------------------------------------------------------ source
def test_install_json_roundtrip_and_unknown(home):
    assert lifecycle.read_install() is None
    install(home)
    assert lifecycle.read_install()["method"] == "uv"
    lifecycle.install_path().write_text(json.dumps({"method": "brew"}))
    assert lifecycle.read_install() is None
    lifecycle.install_path().write_text("{broken")
    assert lifecycle.read_install() is None


def test_latest_tag_ignores_non_semver():
    lines = ["aaa\trefs/tags/v0.2.0", "bbb\trefs/tags/v0.10.1", "ccc\trefs/tags/nightly",
             "ddd\trefs/tags/v1.0.0-rc1", "eee\trefs/tags/0.9.0", ""]
    assert lifecycle.latest_tag(lines) == "v0.10.1"
    assert lifecycle.latest_tag(["x\trefs/tags/latest"]) is None
    assert lifecycle.latest_tag([]) is None


def test_select_source():
    inst = {"method": "uv", "source": "https://x/koi"}
    assert lifecycle.select_source(inst, "1.2.3", ["a\trefs/tags/v9.0.0"]) == ("https://x/koi", "v1.2.3", None)
    assert lifecycle.select_source(inst, "v1.2.3", [])[1] == "v1.2.3"
    assert lifecycle.select_source(inst, None, ["a\trefs/tags/v0.3.0", "b\trefs/tags/v0.2.9"])[1] == "v0.3.0"
    url, ref, note = lifecycle.select_source({"method": "uv"}, None, ["a\trefs/tags/foo"])
    assert (url, ref) == (lifecycle.DEFAULT_REPO, "main") and "main" in note


def test_update_command_per_method(home):
    assert lifecycle.update_command("uv", "U", "v1") == ["uv", "tool", "install", "--force", "git+U@v1"]
    assert lifecycle.update_command("pipx", "U", "v1") == ["pipx", "install", "--force", "git+U@v1"]
    assert lifecycle.update_command("venv", "U", "v1") == [str(home / "venv/bin/pip"), "install", "--upgrade",
                                                            "git+U@v1"]
    with pytest.raises(ValueError):
        lifecycle.update_command("brew", "U", "v1")


# ------------------------------------------------------------------ update
def test_update_refuses_developer_install(home, capsys):
    run = FakeRun()
    assert cli.main(["update"]) == 1
    assert "not installed by install.sh" in capsys.readouterr().out
    assert lifecycle.update(run=run, say=lambda m: None) == 1
    assert run.calls == []


def test_update_flow_latest_tag_restarts(home, monkeypatch):
    inst = install(home, method="pipx")
    Path(inst["bin"]).parent.mkdir(parents=True)
    Path(inst["bin"]).write_text("#!/bin/sh\n")
    run = FakeRun({"git ls-remote": (0, "a\trefs/tags/v0.1.0\nb\trefs/tags/v0.2.0\n"),
                   "docker info": (1, "")})
    stopped, out = [], []
    rc = lifecycle.update(run=run, say=out.append, pid_alive=lambda: 4242, stop=lambda pid: stopped.append(pid) or True)
    assert rc == 0
    j = run.joined()
    assert "pipx install --force git+https://example.invalid/koi@v0.2.0" in j
    assert j[-1] == f"{inst['bin']} up -d"  # the NEW binary, not sys.executable
    assert stopped == [4242]
    assert lifecycle.read_install()["version"] == "0.2.0"
    assert lifecycle.read_install()["method"] == "pipx"
    assert any("docker is not available" in m for m in out)


def test_update_failure_keeps_record(home):
    install(home)
    run = FakeRun({"uv tool install": (1, "")})
    assert lifecycle.update(version="0.5.0", run=run, say=lambda m: None, pid_alive=lambda: None) == 1
    assert lifecycle.read_install()["version"] == "0.1.0"
    assert not any(c.startswith("git ls-remote") for c in run.joined())  # explicit version: no tag lookup


def test_update_no_tags_uses_main_and_rebuilds(home, monkeypatch):
    install(home, method="venv")
    run = FakeRun({"git ls-remote": (0, "")})
    rebuilt, out = [], []
    rc = lifecycle.update(run=run, say=out.append, pid_alive=lambda: None,
                          rebuild=lambda run, say: rebuilt.append(1), dashboard_ensure=lambda g: "http://x")
    assert rc == 0 and rebuilt == [1]
    assert any("main" in m and "no release tags" in m for m in out)
    assert f"{home}/venv/bin/pip install --upgrade git+https://example.invalid/koi@main" in run.joined()
    assert "dashboard: http://x" in out


def test_rebuild_only_on_hash_change(home, monkeypatch):
    code = docker_runner.agent_image_hash()
    monkeypatch.setattr(agent_images, "agent_images", lambda: ["koi-agent:latest", "koi-agent:old", "koi-agent:gone"])
    run = FakeRun({"docker image inspect -f {{ index .Config.Labels \"koi.code\" }} koi-agent:latest": (0, code + "\n"),
                   "docker image inspect -f {{ index .Config.Labels \"koi.code\" }} koi-agent:old": (0, "deadbeef\n"),
                   "docker image inspect": (1, "")})
    built = []
    assert lifecycle.rebuild_agent_images(run=run, build=lambda t: built.append(t) or 0, say=lambda m: None) \
        == ["koi-agent:old"]
    assert built == ["koi-agent:old"]


def test_agent_image_build_has_label(monkeypatch):
    seen = []
    monkeypatch.setattr(docker_runner.subprocess, "call", lambda argv: seen.append(argv) or 0)
    docker_runner.build_image("koi-agent:latest")
    assert f"koi.code={docker_runner.agent_image_hash()}" in seen[0]


def SMOKE_OK():  # the new code still loads the running project ("koi")
    return subprocess.CompletedProcess([], 0, '{"projects": {"koi": "ok"}}', "")


def test_supervisor_self_update_uses_install(home, monkeypatch):
    install(home)
    calls = []

    class E:
        self_updated = True
        notes = []

        def notify(self, msg, **kw):
            self.notes.append((msg, kw))

    sup = supervisor.Supervisor(gcfg=config_mod.GlobalConfig(),
                                update_fn=lambda **kw: calls.append(kw) or 0, smoke_fn=SMOKE_OK)
    sup.engines = {"koi": E()}
    monkeypatch.setattr(supervisor.subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a, 0, "", ""))
    sup.maybe_restart()
    assert calls and calls[0]["restart"] is False and calls[0]["version"] is None
    assert sup.restart_requested

    sup2 = supervisor.Supervisor(gcfg=config_mod.GlobalConfig(), update_fn=lambda **kw: 1, smoke_fn=SMOKE_OK)
    sup2.engines = {"koi": E()}
    sup2.maybe_restart()
    assert not sup2.restart_requested
    assert E.notes[-1][1]["kind"] == "error"


def test_supervisor_without_install_keeps_checkout_flow(home, monkeypatch):
    calls = []
    sup = supervisor.Supervisor(gcfg=config_mod.GlobalConfig(), update_fn=lambda **kw: calls.append(kw) or 0,
                                smoke_fn=SMOKE_OK)

    class E:
        self_updated = True

        def notify(self, *a, **k):
            pass

    sup.engines = {"koi": E()}
    monkeypatch.setattr(supervisor.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, "", ""))
    sup.maybe_restart()
    assert calls == [] and sup.restart_requested


# --------------------------------------------------------------- uninstall
def _plan(home, inst, **kw):
    run = FakeRun()
    defaults = dict(containers=["koi-run-1", "koi-dash", "postgres", "mykoi-x"],
                    images=["koi-agent:latest", "koi-agent:v2", "koi-dash:latest", "python:3.12", "koi-agentx:1"],
                    unit=None, local_bin=home.parent / "lbin" / "koi", project_repos=[home.parent / "repo"],
                    run=run, stop=lambda pid: True, service_uninstall=lambda: 0)
    defaults.update(kw)
    return lifecycle.plan_uninstall(inst, home, **defaults), run


@pytest.mark.parametrize("method,tool", [("uv", "uv tool uninstall koi-factory"),
                                         ("pipx", "pipx uninstall koi-factory"), ("venv", None)])
def test_plan_per_method(home, method, tool):
    inst = install(home, method=method)
    steps, run = _plan(home, inst, pid=99)
    text = [s.description for s in steps]
    assert text[0] == "stop koi (pid 99)"
    assert "remove containers: koi-run-1, koi-dash" in text  # others never matched
    assert "remove images: koi-agent:latest, koi-agent:v2, koi-dash:latest" in text
    assert any(t.startswith("keep ") for t in text)  # default: keep ~/.koi
    if tool:
        assert f"uninstall the tool: {tool}" in text
        assert not any("venv" in t for t in text)
    else:
        assert text[-1] == f"delete {home / 'venv'}"  # venv last
        assert not any(t.startswith("uninstall the tool") for t in text)
    for s in steps:
        if s.path is not None:
            assert lifecycle.safe_target(s.path, home, inst["bin"])
        assert str(home.parent / "repo") not in s.description
    assert run.calls == []  # planning has no side effects


def test_uninstall_removes_the_kai_image_and_volume(home):
    steps, run = _plan(home, install(home), containers=["koi-kai"], images=["koi-kai:latest", "my/koi-kai:latest"],
                       volumes=["koi-kai-run", "pgdata"])
    text = [s.description for s in steps]
    assert text[:3] == ["remove containers: koi-kai", "remove images: koi-kai:latest",
                        "remove docker volume: koi-kai-run"]
    steps[2].action()
    assert run.joined() == ["docker volume rm -f koi-kai-run"]


def test_discover_lists_volumes(home):
    found = lifecycle.discover(FakeRun({"docker volume ls": (0, "koi-kai-run\npgdata\n")}))
    assert found["volumes"] == ["koi-kai-run", "pgdata"]


def test_plan_purge_and_dry_run_cli(home, monkeypatch, capsys):
    install(home, method="venv")
    (home / "projects" / "proj" / "board").mkdir(parents=True)
    (home / "projects" / "proj" / "board" / "T-1.md").write_text("x")
    (home / "config" / "projects").mkdir(parents=True)
    (home / "config" / "projects" / "proj.env").write_text("TOKEN=secret-value\n")
    monkeypatch.setattr(lifecycle, "discover", lambda run=None: dict(
        containers=[], images=[], dashboard_image="koi-dash:latest", unit=home / "none.service",
        local_bin=home.parent / "lbin" / "koi", project_repos=[]))
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    assert cli.main(["--no-input", "system", "uninstall", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "keep " in out and "delete " + str(home / "venv") in out
    assert home.exists()

    assert cli.main(["system", "uninstall", "--purge", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "1 ticket(s)" in out and str(home / "config" / "projects" / "proj.env") in out and "secret-value" not in out
    assert f"delete {home} (tickets" in out
    assert home.exists()  # dry run deletes nothing

    assert cli.main(["system", "uninstall", "--purge"]) == 0
    assert not home.exists()


def test_uninstall_no_input_keeps_home(home, monkeypatch):
    install(home, method="venv")
    (home / "venv" / "bin").mkdir(parents=True)
    monkeypatch.setattr(lifecycle, "discover", lambda run=None: dict(
        containers=[], images=[], dashboard_image="koi-dash:latest", unit=home / "none.service",
        local_bin=home.parent / "lbin" / "koi", project_repos=[]))
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    assert cli.main(["--no-input", "system", "uninstall"]) == 0
    assert home.exists() and not (home / "venv").exists()


def test_local_bin_only_when_ours(home, tmp_path):
    inst = install(home, method="venv")
    (home / "venv" / "bin").mkdir(parents=True)
    (home / "venv" / "bin" / "koi").write_text("")
    lbin = tmp_path / "lbin"
    lbin.mkdir()
    link = lbin / "koi"
    link.symlink_to(home / "venv" / "bin" / "koi")
    steps, _ = _plan(home, inst, local_bin=link)
    assert any(s.path == link for s in steps)
    link.unlink()
    link.write_text("someone else's koi")  # a regular file, not the recorded bin
    steps, _ = _plan(home, inst, local_bin=link)
    assert not any(s.path == link for s in steps)
    steps, _ = _plan(home, {**inst, "bin": str(link)}, local_bin=link)
    assert any(s.path == link for s in steps)


def test_never_deletes_outside_home(home, tmp_path):
    outside = tmp_path / "project"
    outside.mkdir()
    with pytest.raises(RuntimeError):
        lifecycle._remove_path(outside, home, None)
    assert outside.exists()
    # a project repository inside koi_home blocks deleting it
    steps, _ = _plan(home, install(home), delete_home=True, project_repos=[home / "repo"])
    assert not any(s.path == home for s in steps)
    assert any("project repositories live inside" in s.description for s in steps)


def test_plan_runs_service_and_docker_steps(home):
    unit = home.parent / "koi.service"
    unit.write_text("")
    removed = []
    steps, run = _plan(home, install(home), unit=unit, service_uninstall=lambda: removed.append(1))
    for s in steps:
        s.action()
    assert removed == [1]
    j = run.joined()
    assert "docker rm -f koi-run-1 koi-dash" in j
    assert "docker rmi -f koi-agent:latest koi-agent:v2 koi-dash:latest" in j
    assert "uv tool uninstall koi-factory" in j


def test_help_lists_commands(capsys):
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    out = capsys.readouterr().out
    assert "update" in out and "uninstall" in out


def test_supervisor_tick_closes_split_parents(home):
    """The real loop (Supervisor.tick) must close split parents, not only Engine.schedule."""
    calls = []

    class E:
        self_updated = False
        cfg = type("C", (), {"name": "koi"})()

        def __getattr__(self, name):
            return lambda *a, **k: calls.append(name)

        def candidates(self):
            return []

        def prepare_schedule(self):
            calls.append("prepare_schedule")
            return []

        def tick_steps(self, phase):
            return [(lambda: calls.append(f"{phase} step"), None)]

    sup = supervisor.Supervisor(gcfg=config_mod.GlobalConfig(), smoke_fn=SMOKE_OK)
    sup.engines = {"koi": E()}
    sup.process_requests = sup.refresh_projects = sup.write_state = lambda *a, **k: None
    sup.write_history = lambda e: None
    sup.tick()
    assert "prepare_schedule" in calls  # includes _close_split_parents
    assert calls.index("before step") < calls.index("prepare_schedule") < calls.index("after step")
