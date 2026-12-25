import subprocess
from types import SimpleNamespace

import pytest

from koi.executors import credentials
from koi.runners import RunSpec
from koi.runners.docker import DockerRunner
from koi.runners.local import LocalRunner

SECRET = "sk-test-VALUE-123"


def test_secret_env():
    assert credentials.secret_env("claude", "api") == ["ANTHROPIC_API_KEY"]
    assert credentials.secret_env("claude", "subscription") == ["CLAUDE_CODE_OAUTH_TOKEN"]
    assert credentials.secret_env("codex", "subscription") == ["OPENAI_API_KEY"]
    assert credentials.secret_env("copilot", "api") == ["COPILOT_GITHUB_TOKEN"]
    assert credentials.secret_env("gemini", "subscription") == ["GEMINI_API_KEY"]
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


def test_gemini_login_file(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    cfg = SimpleNamespace(billing=SimpleNamespace(mode="subscription"), secret=lambda n: None)
    (tmp_path / ".gemini").mkdir()
    (tmp_path / ".gemini" / "settings.json").write_text("{}")
    assert credentials.auth_files("gemini") == [] and not credentials.has_credential("gemini", cfg)
    f = tmp_path / ".gemini" / "oauth_creds.json"
    f.write_text("{}")
    assert credentials.auth_files("gemini") == [(f, ".gemini/oauth_creds.json")] and credentials.has_credential("gemini", cfg)


def test_has_credential(tmp_path, monkeypatch):
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    cfg = SimpleNamespace(billing=SimpleNamespace(mode="api"), secret=lambda n: SECRET if n == "OPENAI_API_KEY" else None)
    assert credentials.has_credential("codex", cfg)
    assert not credentials.has_credential("claude", cfg)


def test_login_steps(fake_tool):
    from koi import executors, local_ai
    step = credentials.login_steps
    assert step("claude", "subscription", "F") == "Run `claude setup-token`, then paste it after CLAUDE_CODE_OAUTH_TOKEN= in F"
    assert step("claude", "api", "F") == \
        "Get an API key from console.anthropic.com, then paste it after ANTHROPIC_API_KEY= in F"
    assert "`codex login`" in step("codex", "api", "F") and "OPENAI_API_KEY=... to F" in step("codex", "api", "F")
    text = step("local-ai", "api", "F", local_ai.LocalConfig(base_url="http://box:1/v1", model="qwen"))
    assert "http://box:1/v1" in text and "qwen" in text and "local.base_url" in text and "local.model" in text
    assert "KEY" not in text and "token" not in text
    fake_tool.needs = executors.Needs(binary="fake", env=("FAKE_KEY",))
    assert step("fake", "api", "F") == "Log in to fake: add FAKE_KEY=... to F"
    fake_tool.needs = executors.Needs(binary="fake")
    assert step("fake", "api", "F") == step("unknown", "api", "F").replace("unknown", "fake") == "Check the login of fake"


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


def test_docker_mounts_the_gemini_login_read_only(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    host = tmp_path / ".gemini" / "oauth_creds.json"
    host.parent.mkdir()
    host.write_text(SECRET)
    spec = _spec(tmp_path, [(str(h), r) for h, r in credentials.auth_files("gemini")])
    spec.tool, spec.secret_env = "gemini", credentials.secret_env("gemini", "api")
    (spec.workdir / "ctx").mkdir(parents=True)
    monkeypatch.setenv("GEMINI_API_KEY", SECRET)
    seen = []
    monkeypatch.setattr(subprocess, "run", lambda a, **k: seen.append(a) or subprocess.CompletedProcess(a, 0, "", ""))
    DockerRunner(SimpleNamespace(cpus="1", memory="1g", image="img")).start(spec)
    assert f"{host}:/work/home/.gemini/oauth_creds.json:ro" in seen[0] and "GEMINI_API_KEY" in seen[0]
    assert not any(SECRET in a for a in seen[0]) and SECRET not in (spec.workdir / "ctx" / "run.sh").read_text()
    assert not (spec.workdir / "home" / ".gemini" / "oauth_creds.json").exists()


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


@pytest.mark.parametrize("owner, host", [
    ("copilot", ("GH_TOKEN", "COPILOT_HOME", "COPILOT_ALLOW_ALL")),
    ("gemini", ("GOOGLE_API_KEY", "GOOGLE_GENAI_USE_VERTEXAI", "GOOGLE_GENAI_USE_GCA", "GEMINI_CLI_HOME", "GEMINI_SYSTEM_MD"))])
def test_local_drops_host_settings_only_for_their_tool(tmp_path, monkeypatch, owner, host):
    for name in host:
        monkeypatch.setenv(name, "host")
    got = {}
    monkeypatch.setattr(subprocess, "Popen", lambda cmd, env, **k: got.update(env) or SimpleNamespace(pid=1))
    for tool, kept in ((owner, []), ("codex", list(host))):
        spec = _spec(tmp_path / tool, [])
        spec.tool = tool
        (spec.workdir / "ctx").mkdir(parents=True)
        (spec.workdir / "out").mkdir()
        got.clear()
        LocalRunner().start(spec)
        assert [n for n in host if n in got] == kept
