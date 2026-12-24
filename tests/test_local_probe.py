"""`koi doctor` checks of the local-ai server, against a fake OpenAI-compatible server; Docker is always patched."""
import json
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from koi import autoideas, doctor, local_ai, local_probe
from koi.config import Config

SECRET = "s3cr3t-value"
MODEL = "qwen2.5-coder:14b"
REPLY = {"output": [{"content": [{"type": "output_text", "text": "OK"}]}]}
CHAT = {"choices": [{"message": {"content": "OK"}}]}


class Fake:
    """What the server answers (`path -> (status, body)`) and the requests it got."""

    def __init__(self):
        self.answers = {"/v1/models": (200, {"data": [{"id": MODEL}]}), "/v1/responses": (200, REPLY)}
        self.seen = []
        self.location = None
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def _answer(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                fake.seen.append((self.path, self.headers.get("Authorization"), json.loads(body) if body else None))
                status, reply = fake.answers.get(self.path, (404, {}))
                self.send_response(status)
                if fake.location:
                    self.send_header("Location", fake.location)
                self.end_headers()
                self.wfile.write(reply if isinstance(reply, bytes) else json.dumps(reply).encode())

            do_GET = do_POST = _answer

            def log_message(self, *a):
                pass

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_port}/v1"
        threading.Thread(target=self.http.serve_forever, args=(0.01,), daemon=True).start()

    def stop(self):
        self.http.shutdown()
        self.http.server_close()

    def paths(self):
        return [s[0] for s in self.seen]


@pytest.fixture
def server():
    s = Fake()
    yield s
    s.stop()


@pytest.fixture
def cfg(repo, tmp_path, server, monkeypatch):
    monkeypatch.delenv(local_ai.KEY_ENV, raising=False)
    d = tmp_path / "proj"
    d.mkdir()
    c = Config(name="p", repo=repo, dir=d)
    c.tool, c.runner.kind = "local-ai", "local"
    c.local = local_ai.LocalConfig(base_url=server.url, model=MODEL)
    return c


def run(cfg):
    """name -> Check of everything `koi doctor` asks the server; all of them must be warnings."""
    found = local_probe.checks(cfg)
    found += local_probe.prompt_checks(cfg, found)
    assert not any(c.required for c in found)
    return {c.name: c for c in found}


def test_working_server_passes(cfg, server):
    got = run(cfg)
    assert list(got) == [local_probe.ENDPOINT, local_probe.MODEL, local_probe.PROMPT]
    assert all(c.ok for c in got.values()) and 'replied "OK"' in got[local_probe.PROMPT].detail
    assert server.seen[1][2]["max_output_tokens"] == 16 and server.seen[1][2]["model"] == MODEL
    assert [s[1] for s in server.seen] == [None, None]


def test_unused_means_no_lines_and_no_calls(cfg, server, monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("docker called"))
    cfg.tool, cfg.runner.kind = "claude", "docker"
    assert run(cfg) == {} and server.seen == []


def test_fallback_use_is_checked(cfg):
    cfg.tool, cfg.fallback_tool = "claude", "local-ai"
    assert run(cfg)[local_probe.ENDPOINT].ok


def test_stopped_server(cfg, server):
    server.stop()
    (c,) = run(cfg).values()
    assert c.name == local_probe.ENDPOINT and not c.ok and "needed by project" in c.detail
    assert "ollama serve" in c.fix and "local.base_url" in c.fix


@pytest.mark.parametrize("answer,detail,fix", [
    ((500, {}), "HTTP 500", "/v1"), ((404, {}), "HTTP 404", "/v1"), ((401, {}), "HTTP 401", local_ai.KEY_ENV),
    ((200, b"<html>"), "not JSON", "/v1"), ((200, {"models": []}), "not a model list", "/v1"),
])
def test_bad_model_list(cfg, server, answer, detail, fix):
    server.answers["/v1/models"] = answer
    (c,) = run(cfg).values()
    assert not c.ok and detail in c.detail and fix in c.fix


def test_missing_model_names_what_is_there(cfg, server):
    server.answers["/v1/models"] = (200, {"data": [{"id": f"m{i}"} for i in range(7)]})
    got = run(cfg)
    c = got[local_probe.MODEL]
    assert not c.ok and "m0, m1, m2, m3, m4 and 2 more" in c.detail and f"ollama pull {MODEL}" in c.fix
    assert local_probe.PROMPT not in got and server.paths() == ["/v1/models"]


def test_ollama_without_models_and_latest_tag(cfg, server):
    server.answers["/v1/models"] = (200, {"data": None})
    assert "no models" in run(cfg)[local_probe.MODEL].detail
    server.answers["/v1/models"] = (200, {"data": [{"id": "coder:latest"}]})
    cfg.local.model = "coder"
    assert run(cfg)[local_probe.MODEL].ok


@pytest.mark.parametrize("answer,detail", [
    ((500, {"error": {"message": "model requires more system memory"}}), "HTTP 500: model requires more system memory"),
    ((500, {"error": "boom"}), "HTTP 500: boom"), ((200, {"output": None}), "no reply"), ((200, []), "no reply"),
])
def test_prompt_error(cfg, server, answer, detail):
    server.answers["/v1/responses"] = answer
    c = run(cfg)[local_probe.PROMPT]
    assert not c.ok and detail in c.detail and "memory" in c.fix and "local.wire_api" in c.fix


def test_prompt_timeout(cfg, monkeypatch):
    monkeypatch.setattr(local_probe, "_request", lambda *a, **k: (_ for _ in ()).throw(local_probe.ProbeError("no answer in 60 s")))
    (c,) = local_probe.prompt_checks(cfg, [doctor.Check(local_probe.MODEL, True)])
    assert not c.ok and "no answer in 60 s" in c.detail


def test_chat_api_for_old_codex_versions(cfg, server):
    cfg.local.wire_api = "chat"
    server.answers["/v1/chat/completions"] = (200, CHAT)
    assert 'replied "OK"' in run(cfg)[local_probe.PROMPT].detail and server.seen[1][2]["max_tokens"] == 5


def test_responses_api_and_empty_reply(cfg, server):
    server.answers["/v1/responses"] = (200, {"output": [{"type": "reasoning"},
                                                        {"content": [{"type": "output_text", "text": "OK"}]}]})
    assert 'replied "OK"' in run(cfg)[local_probe.PROMPT].detail
    assert "/v1/chat/completions" not in server.paths()
    server.answers["/v1/responses"] = (200, {"output": [{"type": "reasoning"}]})
    c = run(cfg)[local_probe.PROMPT]
    assert c.ok and "answered" in c.detail


def test_key_is_sent_and_never_shown(cfg, server):
    cfg.secrets[local_ai.KEY_ENV] = SECRET
    server.answers["/v1/responses"] = (500, {"error": {"message": f"bad key {SECRET}"}})
    text = "\n".join(c.line() for c in run(cfg).values())
    assert [s[1] for s in server.seen] == [f"Bearer {SECRET}"] * 2
    assert "bad key [hidden]" in text and SECRET not in text


def test_malformed_key_is_not_shown(cfg):
    cfg.secrets[local_ai.KEY_ENV] = f"{SECRET}\nx"
    (c,) = run(cfg).values()
    assert not c.ok and SECRET not in c.line()


def test_key_does_not_follow_a_redirect(cfg, server):
    cfg.secrets[local_ai.KEY_ENV] = SECRET
    server.answers["/v1/models"], server.location = (302, {}), f"{server.url}/elsewhere"
    (c,) = run(cfg).values()
    assert not c.ok and "HTTP 302" in c.detail and server.paths() == ["/v1/models"]


# ---- from a container
def docker(monkeypatch, code, stdout=""):
    calls = []

    def fake(cmd, **kw):
        calls.append((cmd, kw))
        if isinstance(code, Exception):
            raise code
        return SimpleNamespace(returncode=code, stdout=stdout, stderr="")

    monkeypatch.setattr(local_probe.subprocess, "run", fake)
    return calls


def test_container_reaches_the_host(cfg, server, monkeypatch):
    cfg.runner.kind = "docker"
    cfg.secrets[local_ai.KEY_ENV] = SECRET
    calls = docker(monkeypatch, 0)
    assert run(cfg)[local_probe.CONTAINER].ok
    ((cmd, kw),) = calls
    assert "host.docker.internal:host-gateway" in cmd and cfg.runner.image in cmd
    assert cmd[-1] == f"http://host.docker.internal:{server.http.server_port}/v1/models"
    assert not any(SECRET in a for a in cmd) and kw["env"][local_ai.KEY_ENV] == SECRET


def test_container_cannot_reach_the_host(cfg, monkeypatch):
    cfg.runner.kind = "docker"
    docker(monkeypatch, 3, "ConnectionRefusedError\n")
    c = run(cfg)[local_probe.CONTAINER]
    assert not c.ok and "ConnectionRefusedError" in c.detail and "OLLAMA_HOST=0.0.0.0" in c.fix


def test_container_and_a_server_on_another_machine(cfg, monkeypatch):
    cfg.runner.kind = "docker"
    docker(monkeypatch, 3)
    cfg.local.base_url = "http://192.0.2.7:8000/v1"
    c = local_probe._container_check(cfg, None)
    assert not c.ok and "OLLAMA_HOST" not in c.fix and "firewall" in c.fix


@pytest.mark.parametrize("code", [125, FileNotFoundError("docker"), subprocess.TimeoutExpired("docker", 60)])
def test_container_that_did_not_run_is_not_blamed_on_the_server(cfg, monkeypatch, code):
    cfg.runner.kind = "docker"
    docker(monkeypatch, code)
    c = run(cfg)[local_probe.CONTAINER]
    assert not c.ok and "not checked" in c.detail and "docker" in c.fix


@pytest.mark.parametrize("status,code,out", [(200, 0, ""), (500, 3, "HTTP 500")])
def test_script_run_in_the_container(cfg, server, status, code, out):
    server.answers["/v1/models"] = (status, {"data": []})
    r = subprocess.run(["python3", "-c", local_probe._SCRIPT, f"{server.url}/models"], capture_output=True, text=True,
                       env={"PATH": "/usr/local/bin:/usr/bin:/bin", local_ai.KEY_ENV: SECRET})
    assert (r.returncode, r.stdout.strip(), r.stderr) == (code, out, "")
    assert server.seen[0][1] == f"Bearer {SECRET}"


def test_script_does_not_follow_a_redirect(server):
    server.answers["/v1/models"], server.location = (302, {}), f"{server.url}/elsewhere"
    r = subprocess.run(["python3", "-c", local_probe._SCRIPT, f"{server.url}/models"], capture_output=True, text=True,
                       env={"PATH": "/usr/local/bin:/usr/bin:/bin", local_ai.KEY_ENV: SECRET})
    assert [s[:2] for s in server.seen] == [("/v1/models", f"Bearer {SECRET}")]
    assert (r.returncode, r.stdout.strip(), r.stderr) == (3, "HTTP 302", "")


def test_script_with_a_stopped_server(server):
    server.stop()
    r = subprocess.run(["python3", "-c", local_probe._SCRIPT, f"{server.url}/models"], capture_output=True, text=True)
    assert r.returncode == 3 and r.stdout.strip() == "ConnectionRefusedError"


# ---- hooks
def test_doctor_prompts_but_the_health_scan_does_not(cfg, server):
    autoideas.health_alerts(cfg)
    assert server.paths() == ["/v1/models"]
    text, _ = doctor.doctor(cfg, show_all=True)
    assert server.paths()[1:] == ["/v1/models", "/v1/responses"]
    assert all(n in text for n in (local_probe.ENDPOINT, local_probe.MODEL, local_probe.PROMPT))
