"""A new project from the dashboard and its setup chat in kAI (T-479). No Docker, no network."""
import json
import threading

import pytest

from koi import config as config_mod, paths
from koi.board import Board
from koi.kai import container, opening, requests
from koi.supervisor_parts.state_file import submit_request
from koi.web import assets
from test_supervisor_web import call, home, supervisor, web  # noqa: F401  (fixtures)

IDEA = "A habit tracker\nwith streaks"


class Kai:
    """kAI's container: what was done, and what fails."""

    def __init__(self):
        self.calls, self.windows, self.fail = [], {}, {}
        self.go = threading.Event()
        self.go.set()

    def step(self, name):
        self.calls.append(name)
        if name in self.fail:
            raise self.fail[name]

    def ensure(self, building):
        self.step(("ensure", *config_mod.projects()))
        building()
        assert self.go.wait(10)
        self.step("ensured")

    def new_window(self, name, prompt):
        self.step("window")
        self.windows[name] = prompt


@pytest.fixture
def kai(home, monkeypatch):  # noqa: F811
    k = Kai()
    monkeypatch.setattr(container, "check_docker", lambda: k.step("docker"))
    monkeypatch.setattr(container, "ensure", k.ensure)
    monkeypatch.setattr(container, "has_session", lambda: True)
    monkeypatch.setattr(container, "new_window", k.new_window)
    for name, value in (("_thread", None), ("_running", False), ("_again", False), ("_setups", {})):
        monkeypatch.setattr(requests, name, value)
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sk-very-secret")
    yield k
    k.go.set()
    finish()


def finish():
    if requests._thread:
        requests._thread.join(10)
        assert not requests._thread.is_alive()


def create(sup, name="habits", **more):
    path = submit_request("new_project", name=name, idea=IDEA, setup=True, **{"tool": "claude", **more})
    sup.tick()
    return json.loads((paths.requests_dir() / "done" / path.name).read_text())


def failures():
    return [json.loads(p.read_text()) for p in sorted((paths.requests_dir() / "done").glob("*-kai_setup.json"))]


def tickets(name="habits"):
    return Board.for_config(config_mod.load(name)).tickets()


def test_creates_the_project_files_the_idea_once_and_opens_the_chat(kai):
    sup, _ = supervisor()
    result = create(sup)
    finish()
    assert result["ok"] and result["project"] == "habits" and result["no_kai"] is None
    assert [t.title for t in tickets()] == ["A habit tracker"]
    assert list(kai.windows) == ["habits"] and json.dumps(IDEA) in kai.windows["habits"]
    assert tickets()[0].id in kai.windows["habits"]
    assert kai.calls[:2] == ["docker", ("ensure", "habits")]  # its repository gets mounted
    assert requests.read_status()[0] == "started" and not failures() and not requests._setups


def test_the_supervisor_ticks_while_the_image_builds(kai):
    kai.go.clear()
    sup, _ = supervisor()
    create(sup)
    sup.tick()
    assert requests._thread.is_alive() and not kai.windows
    assert requests.read_status()[0] == "starting"


def test_a_project_made_while_kai_starts_gets_its_chat_too(kai):
    kai.go.clear()
    sup, _ = supervisor()
    requests.start()
    create(sup)
    create(sup, "second")
    kai.go.set()
    finish()
    assert set(kai.windows) == {"habits", "second"}
    assert [c for c in kai.calls if c[0] == "ensure"][-1] == ("ensure", "habits", "second")


def test_without_docker_the_project_is_there_and_the_next_start_opens_the_chat(kai, capfd):
    kai.fail["docker"] = RuntimeError("no Docker for sk-very-secret.")
    sup, _ = supervisor()
    assert create(sup)["ok"]
    finish()
    assert len(tickets()) == 1 and not kai.windows
    assert requests.read_status()[:2] == ("error", "no Docker for ***.")
    failed, = failures()
    assert not failed["ok"] and failed["setup"] == "habits" and "no Docker for ***. The project" in failed["message"]
    kai.fail.clear()
    requests.start()  # Try again
    finish()
    assert list(kai.windows) == ["habits"] and len(failures()) == 1
    assert "sk-very-secret" not in "".join(capfd.readouterr())


def test_a_chat_that_does_not_open_is_named_and_not_tried_again(kai):
    kai.fail["window"] = RuntimeError("no space")
    sup, _ = supervisor()
    create(sup)
    finish()
    assert 'say "set up habits"' in failures()[0]["message"] and not requests._setups
    assert requests.read_status()[0] == "started"


def test_a_session_that_never_comes_is_an_error(kai, monkeypatch):
    monkeypatch.setattr(opening, "wait_for_session", lambda: "its terminal did not open")
    sup, _ = supervisor()
    create(sup)
    finish()
    assert requests.read_status()[:2] == ("error", "its terminal did not open") and failures()


def test_another_tool_without_a_claude_login_never_meets_kai(kai, monkeypatch):
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN")
    sup, _ = supervisor()
    result = create(sup, tool="codex")
    assert result["ok"] and result["no_kai"] == "it runs on Claude, and this project uses codex"
    assert len(tickets()) == 1 and kai.calls == [] and requests._thread is None


def test_a_taken_name_starts_nothing(kai):
    sup, _ = supervisor()
    create(sup)
    finish()
    kai.calls.clear()
    result = create(sup)
    assert not result["ok"] and "already exists" in result["message"]
    assert kai.calls == [] and len(tickets()) == 1


def test_an_error_after_the_project_keeps_the_result_ok(kai, monkeypatch):
    monkeypatch.setattr(requests, "write_status", lambda *a: (_ for _ in ()).throw(OSError("disk full")))
    sup, _ = supervisor()
    result = create(sup)
    assert result["ok"] and "disk full" in result["no_kai"]


def test_without_setup_nothing_changes(kai):
    sup, _ = supervisor()
    submit_request("new_project", name="plain", idea="x", tool="claude")
    sup.tick()
    assert config_mod.exists("plain") and kai.calls == []


# ------------------------------------------------------------------ the page
def test_the_api_queues_setup_and_names_the_request(web, home):  # noqa: F811
    status, body = call(web + "/api/projects", {"mode": "new", "name": "fresh", "idea": IDEA, "setup": True})
    body = json.loads(body)
    assert status == 200
    path = paths.requests_dir() / body["request"]
    assert json.loads(path.read_text())["setup"] is True
    assert call(web + "/api/projects", {"mode": "new", "name": "fresh", "setup": True})[0] == 400
    call(web + "/api/projects", {"mode": "new", "name": "other"})
    assert [json.loads(p.read_text())["setup"] for p in sorted(paths.requests_dir().glob("*.json"))] == [True, False]


def test_the_page_waits_for_the_result_and_only_watches_kai():
    js = assets.js_bundle().decode()
    assert "setup:true" in js and "projectCreated(o)" in js and "kaiShow(true, true, true)" in js
    assert 'watch ? api("/api/kai")' in js and 'id="homeNote" role="status"' in (assets.STATIC / "index.html").read_text()


def test_a_failed_setup_closes_the_panel_without_a_chat():
    js = assets.js_bundle().decode()
    assert "r.setup ? setupFailed(r)" in js
    body = js.split("function setupFailed(r){", 1)[1].split("\n}\n", 1)[0]
    assert "homeNote(r.message, true)" in body and "kaiShow(false)" in body
    assert "if (!kai.open || kai.ws) return;" in body  # a connected terminal stays open
