import subprocess
from types import SimpleNamespace

from koi.executors import credentials
from koi.runners import RunSpec
from koi.runners.docker import DockerRunner
from koi.runners.local import LocalRunner

SECRET = "sk-test-VALUE-123"


def test_secret_env():
    assert credentials.secret_env("claude", "api") == ["ANTHROPIC_API_KEY"]
    assert credentials.secret_env("claude", "subscription") == ["CLAUDE_CODE_OAUTH_TOKEN"]
    assert credentials.secret_env("codex", "subscription") == ["OPENAI_API_KEY"]
    assert credentials.secret_env("command", "api") == []


def test_auth_files(tmp_path, monkeypatch):
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert credentials.auth_files("codex") == []
    (tmp_path / ".codex").mkdir()
    f = tmp_path / ".codex" / "auth.json"
    f.write_text("{}")
    assert credentials.auth_files("codex") == [(f, ".codex/auth.json")]
    assert credentials.auth_files("claude") == []
    other = tmp_path / "ch"
    other.mkdir()
    (other / "auth.json").write_text("{}")
    monkeypatch.setenv("CODEX_HOME", str(other))
    assert credentials.auth_files("codex") == [(other / "auth.json", ".codex/auth.json")]


def test_has_credential(tmp_path, monkeypatch):
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    cfg = SimpleNamespace(billing=SimpleNamespace(mode="api"), secret=lambda n: SECRET if n == "OPENAI_API_KEY" else None)
    assert credentials.has_credential("codex", cfg)
    assert not credentials.has_credential("claude", cfg)


def _spec(tmp_path, auth):
    return RunSpec(run_id=7, ticket_id="T-1", role="programmer", model="m", workdir=tmp_path / "w", tools=[],
                   max_turns=1, secret_env=["OPENAI_API_KEY"], tool="codex", auth_files=auth)


def test_docker_args(tmp_path, monkeypatch):
    host = tmp_path / "auth.json"
    host.write_text("{}")
    spec = _spec(tmp_path, [(str(host), ".codex/auth.json")])
    (spec.workdir / "ctx").mkdir(parents=True)
    monkeypatch.setenv("OPENAI_API_KEY", SECRET)
    seen = []
    monkeypatch.setattr(subprocess, "run", lambda a, **k: seen.append(a) or subprocess.CompletedProcess(a, 0, "", ""))
    DockerRunner(SimpleNamespace(cpus="1", memory="1g", image="img")).start(spec)
    argv = seen[0]
    assert (spec.workdir / "home" / ".codex").is_dir()
    assert f"{host}:/work/home/.codex/auth.json:ro" in argv
    assert "OPENAI_API_KEY" in argv and not any(SECRET in a for a in argv)


def test_docker_no_auth_file(tmp_path, monkeypatch):
    spec = _spec(tmp_path, [])
    (spec.workdir / "ctx").mkdir(parents=True)
    seen = []
    monkeypatch.setattr(subprocess, "run", lambda a, **k: seen.append(a) or subprocess.CompletedProcess(a, 0, "", ""))
    DockerRunner(SimpleNamespace(cpus="1", memory="1g", image="img")).start(spec)
    assert not any(a.endswith(":ro") for a in seen[0])


def test_local_symlink_and_env(tmp_path, monkeypatch):
    host = tmp_path / "auth.json"
    host.write_text("{}")
    spec = _spec(tmp_path, [(str(host), ".codex/auth.json")])
    (spec.workdir / "ctx").mkdir(parents=True)
    (spec.workdir / "out").mkdir()
    monkeypatch.setenv("OPENAI_API_KEY", SECRET)
    monkeypatch.setenv("CODEX_HOME", "/elsewhere")
    got = {}

    class P:
        pid = 1

    def popen(cmd, env, **k):
        got.update(env)
        return P()
    monkeypatch.setattr(subprocess, "Popen", popen)
    LocalRunner().start(spec)
    assert (spec.workdir / "home" / ".codex" / "auth.json").resolve() == host.resolve()
    assert got["OPENAI_API_KEY"] == SECRET and "CODEX_HOME" not in got
    spec.secret_env = []
    got.clear()
    LocalRunner().start(spec)
    assert "OPENAI_API_KEY" not in got
