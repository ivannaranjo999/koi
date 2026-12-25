"""The koi-kai container: docker arguments, image, start, keep, recreate (T-451). No Docker here."""

import os
import subprocess
from pathlib import Path

import pytest

from kai_helpers import SECRET, add_project, make_home, write
from koi import config as config_mod
from koi.kai import container, mounts

TOKEN = "CLAUDE_CODE_OAUTH_TOKEN"


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = make_home(tmp_path)
    monkeypatch.setenv("KOI_HOME", str(h))
    return h


class Docker:
    """A fake docker with one container and image labels. `race`: another caller wins at `docker run`."""

    def __init__(self):
        self.calls, self.envs, self.images, self.running = [], [], {container.BASE_IMAGE: {}}, None
        self.fail, self.race = "", False

    def __call__(self, *args, env=None):
        self.calls.append(args)
        rc, out, err = 0, "", ""
        if args[:2] == ("image", "inspect"):
            labels = self.images.get(args[-1])
            rc, out = (1, "") if labels is None else (0, labels.get(args[3].split('"')[1], ""))
        elif args[0] == "build":
            self.images[args[args.index("-t") + 1]] = dict([args[args.index("--label") + 1].split("=", 1)])
        elif args[0] == "inspect":
            rc, out = (1, "") if self.running is None else (0, "|".join(["true", *self.running]))
        elif args[0] == "rm":
            self.running = None
        elif args[0] == "run":
            self.envs.append(env)
            if self.fail:
                rc, err = 125, self.fail
            if self.race or not self.fail:
                self.running = container._labels(list(args))
        return subprocess.CompletedProcess(args, rc, out, err)

    def count(self, verb):
        return sum(c[0] == verb for c in self.calls)


@pytest.fixture
def docker(monkeypatch):
    d = Docker()
    monkeypatch.setattr(container, "_docker", d)
    monkeypatch.setattr(container, "code_hash", lambda: "c1")
    monkeypatch.setattr(container.docker_runner, "build_image", lambda *a, **k: pytest.fail("built the agent image"))
    return d


def test_run_args(home):
    plan = mounts.plan()
    a = container.run_args(plan, "c1", str(home), TOKEN, "opus", 1000, 1001, tz="Europe/Madrid")
    assert a[0] == "run" and a[-1] == "koi-kai:latest"
    assert a[a.index("--name") + 1] == "koi-kai" and a[a.index("--restart") + 1] == "no"
    assert a[a.index("--user") + 1] == "1000:1001" and a[a.index("-w") + 1] == str(home)
    assert [a[i + 1] for i, x in enumerate(a) if x == "-e"] == [
        f"KOI_HOME={home}", f"HOME={home}/kai", "KOI_KAI=1", "KOI_KAI_MODEL=opus", TOKEN, "TZ=Europe/Madrid"]
    volumes = [a[i + 1] for i, x in enumerate(a) if x == "-v"]
    assert volumes == [m.arg() for m in plan.mounts] + ["koi-kai-run:/run/koi-kai"]
    assert "-p" not in a and "--publish" not in a and "--privileged" not in a and "--network" not in a
    text = " ".join(a)
    assert SECRET not in text and "docker.sock" not in text and ".ssh" not in text
    assert str(Path.home()) not in [v.split(":")[0] for v in volumes]


def test_first_start_builds_and_runs(home, docker):
    assert container.ensure() is True
    assert docker.count("build") == 1 and docker.count("run") == 1
    assert docker.envs[0][TOKEN] == SECRET
    assert not any(SECRET in x for c in docker.calls for x in c)
    assert (home / "kai/CLAUDE.md").exists()
    empty = home / "state/kai-empty"
    assert empty.read_bytes() == b"" and empty.stat().st_mode & 0o777 == 0o444


def test_a_running_container_is_kept(home, docker):
    container.ensure()
    assert container.ensure() is False
    assert docker.count("run") == 1 and docker.count("rm") == 1


def _new_project(home, monkeypatch):
    (home.parent / "code/c").mkdir()
    add_project(home, "c", home.parent / "code/c")


CHANGES = {
    "project": _new_project,
    "env": lambda home, mp: write(home / "config/projects/later.env"),
    "repo env": lambda home, mp: write(home.parent / "code/b/.env"),
    "replaced env": lambda home, mp: os.replace(write(home / "config/new"), home / "config/projects/a.env"),
    "code": lambda home, mp: mp.setattr(container, "code_hash", lambda: "c2"),
    "model": lambda home, mp: write(home / "config/koi.yaml", "kai:\n  model: sonnet\n"),
    "billing": lambda home, mp: write(home / "config/koi.yaml", "defaults:\n  billing:\n    mode: api\n"),
}


@pytest.mark.parametrize("change", CHANGES)
def test_a_change_recreates(home, docker, monkeypatch, change):
    container.ensure()
    CHANGES[change](home, monkeypatch)
    assert container.ensure() is True
    assert docker.count("run") == 2
    assert docker.count("build") == (2 if change == "code" else 1)
    assert container.ensure() is False


def test_a_stopped_container_is_started_again(home, docker):
    container.ensure()
    docker.running = None
    assert container.ensure() is True
    assert docker.count("build") == 1


def test_two_callers_at_once(home, docker):
    docker.fail, docker.race = "Conflict. The container name is already in use", True
    assert container.ensure() is False


def test_a_failed_start_is_an_error(home, docker):
    docker.fail = "no space left"
    with pytest.raises(RuntimeError, match="no space left"):
        container.ensure()


def test_env_made_during_the_build_is_hidden(home, docker, monkeypatch):
    monkeypatch.setattr(container, "build", lambda code: write(home / "config/projects/late.env"))
    container.ensure()
    run = next(c for c in docker.calls if c[0] == "run")
    assert any(x.endswith("/config/projects/late.env:ro") for x in run)


def test_skipped_repos_are_printed(home, docker, capsys):
    add_project(home, "me", Path.home())
    container.ensure()
    assert "project me: not visible to kAI" in capsys.readouterr().err
    container.ensure()
    assert capsys.readouterr().err == ""  # only when it starts


def test_credential(home):
    def cred(mode=None):
        defaults = {"billing": {"mode": mode}} if mode else {}
        return container.credential(config_mod.GlobalConfig(defaults=defaults))

    assert cred() == (TOKEN, SECRET)
    assert cred("api") == ("ANTHROPIC_API_KEY", SECRET + "-api")
    write(home / "config/secrets.env", "")
    config_mod.load("a")  # a project's .env must not become kAI's login
    assert cred() is None  # Claude Code asks for a login
    with pytest.raises(RuntimeError) as e:
        cred("api")
    assert "config/secrets.env" in str(e.value) and "ANTHROPIC_API_KEY" in str(e.value) and SECRET not in str(e.value)


def test_starts_without_a_token(home, docker):
    write(home / "config/secrets.env", "")
    assert container.ensure() is True
    run = next(c for c in docker.calls if c[0] == "run")
    assert TOKEN not in run and "ANTHROPIC_API_KEY" not in run
    assert not (home / "kai/.claude.json").exists()  # so Claude Code starts with its login screen
    assert container.ensure() is False


def test_no_docker(home, monkeypatch):
    def missing(*args, env=None):
        raise FileNotFoundError(2, "No such file or directory", "docker")

    monkeypatch.setattr(container, "_docker", missing)
    with pytest.raises(RuntimeError, match="needs Docker"):
        container.ensure()


def test_agent_image_is_built_first_and_needs_claude(home, docker, monkeypatch):
    built = []
    del docker.images[container.BASE_IMAGE]
    monkeypatch.setattr(container.docker_runner, "build_image",
                        lambda tag, tools=None: built.append(tag) or docker.images.update({tag: {}}) or 0)
    container.ensure()
    assert built == ["koi-agent:latest"]
    docker.images = {container.BASE_IMAGE: {"koi.tools": "codex"}}
    docker.running = None
    with pytest.raises(RuntimeError, match="no Claude Code"):
        container.ensure()


def test_build_context(tmp_path):
    container.write_context(tmp_path)
    assert (tmp_path / "koi/_version.txt").read_text()
    for rel in ("koi/kai/session.sh", "koi/kai/tmux.conf", "koi/kai/brief.md", "koi/docs/kai.md", "koi-command"):
        assert (tmp_path / rel).is_file() and not (tmp_path / rel).is_symlink()
    text = (tmp_path / "Dockerfile").read_text()
    assert text.startswith("FROM koi-agent:latest\n") and "chmod 1777 /run/koi-kai" in text


def test_code_hash_covers_every_suffix(tmp_path, monkeypatch):
    package = tmp_path / "koi"
    docs = tmp_path / "docs"
    monkeypatch.setattr(container, "PACKAGE", package)
    write(docs / "a.md", "1")
    for name in ("a.py", "b.sh", "c.css", "d.js", "noext"):
        write(package / name, "1")
    (package / "docs").symlink_to(docs)
    seen = {container.code_hash()}
    for path in (package / "a.py", package / "b.sh", package / "c.css", package / "d.js", package / "noext", docs / "a.md"):
        path.write_text("2")
        seen.add(container.code_hash())
    assert len(seen) == 7
    write(package / "__pycache__/a.pyc", "x")
    assert container.code_hash() in seen


def test_shell_files_ship_in_the_package():
    text = (Path(__file__).resolve().parent.parent / "pyproject.toml").read_text()
    assert '"kai/*.sh"' in text and '"kai/*.conf"' in text


def test_building_is_announced_only_when_an_image_is_built(home, docker):
    said = []
    assert container.ensure(building=lambda: said.append(docker.count("build"))) is True
    assert said == [0]  # before the build, not after
    docker.running = None
    assert container.ensure(building=lambda: said.append("again")) is True and said == [0]
