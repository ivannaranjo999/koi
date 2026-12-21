import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from koi.mcp import Server
from koi.mcp_probe import ProbeResult, localhost_warning, probe
from tests.fake_mcp_server import HttpFake

FAKE = str(Path(__file__).parent / "fake_mcp_server.py")


def stdio(mode="ok", **kw):
    return Server(name="s", command=sys.executable, args=[FAKE, mode], **kw)


def run(server, **kw):
    kw.setdefault("secrets", {}); kw.setdefault("runner_kind", "local"); kw.setdefault("image", "img")
    return probe(server, **kw)


@pytest.fixture
def http():
    made = []
    def make(mode="ok"):
        f = HttpFake(mode); made.append(f); return f
    yield make
    for f in made:
        f.close()


def test_stdio_ok():
    r = run(stdio())
    assert (r.status, r.server_name, r.server_version, r.tools) == ("ok", "fake", "1.2", ["alpha", "beta"])
    assert ProbeResult.from_dict(r.to_dict()) == r


def test_http_ok_and_headers(http):
    f = http()
    s = Server(name="h", transport="http", url=f.url, secret_headers={"Authorization": "TOK"})
    r = run(s, secrets={"TOK": "s3cret"})
    assert r.status == "ok" and r.tools == ["alpha", "beta"]
    assert f.seen[0][0]["Authorization"] == "s3cret"
    assert f.seen[-1][0].get("Mcp-Session-Id") == "sess1"
    assert "s3cret" not in json.dumps(r.to_dict())


def test_http_sse_body(http):
    r = run(Server(name="h", transport="http", url=http("sse-body").url))
    assert r.status == "ok" and r.server_name == "fake"


@pytest.mark.parametrize("mode", ["401", "403"])
def test_http_auth(http, mode):
    r = run(Server(name="h", transport="http", url=http(mode).url))
    assert (r.status, r.error_kind) == ("down", "auth")


def test_http_unreachable():
    r = run(Server(name="h", transport="http", url="http://127.0.0.1:9/x"), timeout_s=3)
    assert r.error_kind == "unreachable"


def test_http_timeout(http):
    t = time.monotonic()
    r = run(Server(name="h", transport="http", url=http("hang").url), timeout_s=1)
    assert r.error_kind == "timeout" and time.monotonic() - t < 3


def test_sse_connect_only(http):
    r = run(Server(name="h", transport="sse", url=http().url))
    assert r.status == "ok" and r.tools == [] and "legacy sse" in r.error


def test_stdio_timeout_kills_child():
    procs = []
    def popen(*a, **k):
        p = subprocess.Popen(*a, **k); procs.append(p); return p
    t = time.monotonic()
    r = run(stdio("hang"), timeout_s=1, popen=popen)
    assert (r.status, r.error_kind) == ("down", "timeout") and time.monotonic() - t < 3
    assert procs[0].poll() is not None


def test_stdio_bad_is_protocol():
    r = run(stdio("bad"))
    assert r.error_kind == "protocol" and "boom" in r.error


def test_missing_binary():
    r = run(Server(name="s", command="/nonexistent/xyz"))
    assert r.error_kind == "missing_binary"


def test_missing_env_names_variable():
    r = run(stdio(secret_env=["MY_KEY"]), secrets={"OTHER": "x"})
    assert r.error_kind == "missing_env" and "MY_KEY" in r.error
    r = run(Server(name="h", transport="http", url="http://x", secret_headers={"A": "HV"}))
    assert r.error_kind == "missing_env" and "HV" in r.error


def test_slow():
    assert run(stdio(), slow_ms=-1).status == "slow"


class FakeProc:
    def __init__(self, code=127, err="exec: not found: executable file not found in $PATH\n"):
        import io
        self.stdin, self.stdout, self.stderr = io.StringIO(), io.StringIO(""), io.StringIO(err)
        self.returncode, self.pid = code, 1
    def poll(self): return self.returncode
    def kill(self): pass
    def wait(self, timeout=None): return self.returncode


def test_docker_argv_and_no_secret_leak(monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: None)
    seen = {}
    def popen(argv, **kw):
        seen["argv"], seen["env"] = argv, kw["env"]
        return FakeProc()
    s = stdio(secret_env=["MY_KEY"], env={"PLAIN": "v"})
    s.command, s.args = "mytool", ["--x"]
    r = run(s, secrets={"MY_KEY": "topsecret"}, runner_kind="docker", image="img:1", popen=popen)
    a = seen["argv"]
    assert a[:4] == ["docker", "run", "-i", "--rm"] and a[a.index("--entrypoint") + 1] == "mytool"
    assert a[-2:] == ["img:1", "--x"] and "MY_KEY" in a and "PLAIN" in a
    assert not any("topsecret" in x for x in a) and seen["env"]["MY_KEY"] == "topsecret"
    assert r.error_kind == "missing_binary" and "topsecret" not in json.dumps(r.to_dict())


def test_error_scrubbed():
    def popen(argv, **kw):
        return FakeProc(1, "bad token topsecret\n")
    r = run(stdio(secret_env=["K"]), secrets={"K": "topsecret"}, popen=popen)
    assert r.error_kind == "protocol" and "topsecret" not in r.error and "***" in r.error


def test_localhost_warning():
    s = Server(name="h", transport="http", url="http://localhost:8080/x")
    assert "container" in localhost_warning(s, "docker")
    assert localhost_warning(s, "local") is None
    assert localhost_warning(Server(name="h", transport="http", url="https://a.com"), "docker") is None
