"""`koi chat` (T-452): start, wait, attach, and each error text. No Docker here."""
import subprocess
import sys

import pytest

from kai_helpers import make_home
from koi import cli, config as config_mod
from koi.commands import chat_cmd
from koi.kai import container, opening

GUARD = "koi-kai: stopping, these files must be hidden but can be read: /k/config/secrets.env"


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = make_home(tmp_path)
    monkeypatch.setenv("KOI_HOME", str(h))
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)
    return h


@pytest.fixture
def terminal(monkeypatch):
    monkeypatch.setattr(chat_cmd, "in_terminal", lambda: True)


class Docker:
    """koi-kai as docker sees it. `sessions`: answers of has-session, the last one repeats."""

    def __init__(self):
        self.state, self.sessions, self.log, self.calls = "true", [True], "", []
        self.version = (0, "27.0", "")

    def __call__(self, *args, env=None):
        self.calls.append(args)
        rc, out, err = 0, "", ""
        if args[0] == "version":
            rc, out, err = self.version
        elif args[0] == "inspect":
            rc, out = (1, "") if self.state is None else (0, self.state + "\n")
        elif args[0] == "exec":
            rc = 0 if (self.sessions.pop(0) if len(self.sessions) > 1 else self.sessions[0]) else 1
        elif args[0] == "logs":
            err = self.log
        return subprocess.CompletedProcess(args, rc, out, err)


@pytest.fixture
def docker(monkeypatch, terminal):
    """A container that is there; `ensure` has its own tests in test_kai_container.py."""
    d = Docker()
    clock = [0.0]
    d.clock, d.attached, d.exit = clock, [], 0

    def attach(argv, **kw):
        assert not kw.get("capture_output")
        d.attached.append(argv)
        return subprocess.CompletedProcess(argv, d.exit)

    monkeypatch.setattr(container, "_docker", d)
    monkeypatch.setattr(container.subprocess, "run", attach)
    monkeypatch.setattr(container, "ensure", lambda building: False)
    monkeypatch.setattr(opening.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(opening.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))
    return d


def test_attaches_and_returns_the_exit_code(docker, capsys):
    docker.exit = 3
    assert cli.main(["chat"]) == 3
    assert docker.attached == [["docker", "exec", "-it", "koi-kai", "tmux", "attach", "-t", "kai"]]
    out, err = capsys.readouterr()
    assert out == "Opening kAI. To leave: /exit, or Ctrl-b then d while it works. `koi chat` continues the chat.\n" and err == ""


def test_waits_for_the_session_of_a_fresh_container(docker):
    docker.sessions = [False, False, False, True]
    assert cli.main(["chat"]) == 0
    assert docker.clock[0] == pytest.approx(0.75) and len(docker.attached) == 1


def test_gives_up_after_ten_seconds(docker, capsys):
    docker.sessions = [False]
    assert cli.main(["chat"]) == 1
    assert 10 <= docker.clock[0] < 11 and not docker.attached
    assert "did not open within 10 seconds" in capsys.readouterr().err


def test_guard_stopped_it_before_the_session(docker, capsys):
    docker.sessions, docker.state, docker.log = [False], "false", GUARD + "\n"
    assert cli.main(["chat"]) == 1
    err = capsys.readouterr().err
    assert "secrets guard" in err and "/k/config/secrets.env" in err and not docker.attached


@pytest.mark.parametrize("state, log, text", [
    ("false", GUARD, "secrets guard stopped it"),
    ("false", "koi-kai: the tmux session ended", "kAI stopped by itself: the tmux session ended."),
    ("false", "", "kAI stopped by itself. `docker logs koi-kai`"),
    (None, "", "by `koi down`"),
])
def test_container_ends_while_attached(docker, monkeypatch, capsys, state, log, text):
    docker.log = log
    monkeypatch.setattr(container, "attach", lambda: setattr(docker, "state", state) or 137)
    assert cli.main(["chat"]) == 137
    assert text in capsys.readouterr().err


def test_says_when_an_image_is_built(docker, monkeypatch, capsys):
    monkeypatch.setattr(container, "ensure", lambda building: building() or True)
    assert cli.main(["chat"]) == 0
    assert capsys.readouterr().out.count("Building kAI's image") == 1


def test_no_terminal(monkeypatch, capsys):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    monkeypatch.setattr(container, "ensure", lambda **k: pytest.fail("started"))
    assert cli.main(["chat"]) == 2
    assert capsys.readouterr().err == "koi: `koi chat` needs a terminal\n"


def test_docker_is_not_installed(terminal, monkeypatch, capsys):
    def missing(*a, env=None):
        raise FileNotFoundError(2, "No such file", "docker")

    monkeypatch.setattr(container, "_docker", missing)
    assert cli.main(["chat"]) == 1
    assert "kAI needs Docker, which is not installed" in capsys.readouterr().err


def test_docker_is_not_running(docker, capsys):
    docker.version = (1, "", "Cannot connect to the Docker daemon")
    assert cli.main(["chat"]) == 1
    err = capsys.readouterr().err
    assert "not running or not reachable" in err and "Cannot connect" in err and not docker.attached


def test_no_api_key_names_the_file(home, terminal, monkeypatch, capsys):
    (home / "config/secrets.env").write_text("ANTHROPIC_API_KEY=\n")
    monkeypatch.setattr(container.config_mod, "load_global",
                        lambda: config_mod.GlobalConfig(defaults={"billing": {"mode": "api"}}))
    monkeypatch.setattr(container, "_docker", Docker())
    assert cli.main(["chat"]) == 1
    err = capsys.readouterr().err
    assert "needs an API key" in err and str(home / "config/secrets.env") in err


def test_ctrl_c_while_starting(docker, monkeypatch):
    def interrupted(building):
        raise KeyboardInterrupt

    monkeypatch.setattr(container, "ensure", interrupted)
    assert cli.main(["chat"]) == 130
