"""T-503: the dashboard offers the AI tool of a new or added project; the supervisor finds the tools on the host."""

import json
import threading

import pytest
import yaml

from koi import config as config_mod
from koi import executors, first_tool, paths, tool_offer
from koi.supervisor import submit_request
from koi.web import assets
from koi.web.api_actions import post_action
from koi.web.api_board import overview
from koi.web.common import ApiError

from test_supervisor_web import home, make_repo, supervisor  # noqa: F401 (home is a fixture)

URL = "http://localhost:11434/v1"


@pytest.fixture
def machine(monkeypatch):
    def have(*clis, server=None):
        def probe(url):
            if server is None:
                raise OSError("no server")
            return server
        monkeypatch.setattr(first_tool, "_which", lambda b: f"/bin/{b}" if b in clis else None)
        monkeypatch.setattr(first_tool, "_probe", probe)
    return have


def scanned():
    """A supervisor whose first scan has ended."""
    sup, _ = supervisor()
    sup.tools.refresh()
    sup.tools._thread.join(5)
    return sup


def raw(name):
    return yaml.safe_load(paths.project_config(name).read_text())


def results():
    return [json.loads(p.read_text()) for p in sorted((paths.requests_dir() / "done").glob("*.json"))]


def queued():
    return [json.loads(p.read_text()) for p in sorted(paths.requests_dir().glob("*.json"))]


def add(repo, **kw):
    return post_action("/api/projects", {"mode": "add", "repo": str(repo), **kw})


def new(name, **kw):
    return post_action("/api/projects", {"mode": "new", "name": name, "idea": "Track habits", **kw})


def test_chosen_tool_reaches_the_project(home, tmp_path, machine):
    machine("claude", "codex")
    sup = scanned()
    add(make_repo(tmp_path, "one"), tool="codex")
    new("two", tool="codex")
    sup.process_requests()
    assert config_mod.load("one").tool == config_mod.load("two").tool == "codex"
    assert all(r["ok"] and "codex" in r["message"] and "`koi doctor`" in r["message"] for r in results())


def test_local_ai_saves_model_and_address(home, tmp_path):
    sup = scanned()
    add(make_repo(tmp_path, "one"), tool="local-ai", local_model="qwen:7b", local_url="http://box:1234/v1")
    new("two", local_model="qwen:7b")  # a model alone means local-ai, like the CLI flags
    sup.process_requests()
    one, two = config_mod.load("one"), config_mod.load("two")
    assert (one.tool, one.local.model, one.local.base_url) == ("local-ai", "qwen:7b", "http://box:1234/v1")
    assert (two.tool, two.local.model, two.local.base_url) == ("local-ai", "qwen:7b", URL)


@pytest.mark.parametrize("body, text", [
    ({"tool": "local-ai"}, "needs a model"),
    ({"tool": "local-ai", "local_model": "  "}, "needs a model"),
    ({"tool": "local-ai", "local_model": "a\nb"}, "one line"),
    ({"tool": "local-ai", "local_model": "m", "local_url": "ftp://x"}, "http://"),
    ({"tool": "local-ai", "local_model": "m", "local_url": "http://me:pw@x/v1"}, "must not contain a login"),
    ({"tool": "gemini"}, "unknown AI tool"),
    ({"tool": "codex", "local_model": "m"}, "only for local-ai"),
])
@pytest.mark.parametrize("mode", ["add", "new"])
def test_bad_choice_is_refused_and_nothing_is_queued(home, tmp_path, mode, body, text):
    with pytest.raises(ApiError, match=text) as e:
        add(tmp_path, **body) if mode == "add" else new("two", **body)
    assert e.value.status == 400 and "pw" not in str(e.value)
    assert queued() == []


def test_supervisor_checks_the_request_file_too(home, tmp_path):
    submit_request("add_project", repo=str(make_repo(tmp_path, "one")), tool="local-ai")
    submit_request("new_project", name="two", tool="gemini")
    scanned().process_requests()
    assert [r["ok"] for r in results()] == [False, False]
    assert config_mod.projects() == [] and not (tmp_path / "code" / "two").exists()


def test_machine_wide_model_is_enough(home):
    paths.global_config().write_text("defaults:\n  local: {model: big}\n")
    new("two", tool="local-ai")
    assert queued()[0]["tool"] == "local-ai"
    assert overview()["ai_tools"]["local"] == {"base_url": URL, "model": "big"}


def test_request_without_tool_takes_the_machines_default(home, tmp_path, machine):
    machine("codex")
    new("before")  # handled before the first scan ended
    assert "tool" not in queued()[0]
    supervisor()[0].process_requests()
    submit_request("add_project", repo=str(make_repo(tmp_path, "one")))
    scanned().process_requests()
    assert config_mod.load("before").tool == config_mod.load("one").tool == "codex"
    machine()
    submit_request("new_project", name="plain")
    scanned().process_requests()
    assert raw("plain")["tool"] == executors.DEFAULT


def test_host_tools_travel_through_state_json(home, machine):
    machine("codex", server=["qwen"])
    scanned().write_state()
    machine()  # the dashboard's container has no tool
    assert overview()["ai_tools"] == {"detected": ["codex", "local-ai"], "choices": executors.project_names(),
                                      "default": "codex", "local": {"base_url": URL, "model": ""}}
    paths.global_config().write_text("new_project_tool: local-ai\n")  # changed since the last tick
    assert overview()["ai_tools"]["default"] == "local-ai"


@pytest.mark.parametrize("ai_tools", [None, "x", {"detected": "x", "choices": ["nope"], "default": ["codex"]}])
def test_old_or_odd_state_offers_every_tool_with_claude_chosen(home, ai_tools):
    paths.state_json().parent.mkdir(parents=True, exist_ok=True)
    paths.state_json().write_text(json.dumps({"supervisor": {}, "projects": {}, **({"ai_tools": ai_tools} if ai_tools else {})}))
    got = overview()["ai_tools"]
    assert (got["detected"], got["choices"], got["default"]) == (None, executors.project_names(), "claude")


def test_scan_never_blocks_a_tick_and_runs_every_few_minutes(home, monkeypatch):
    gate, calls = threading.Event(), []

    def slow(url):
        calls.append(url)
        gate.wait(5)
        return []
    monkeypatch.setattr(first_tool, "_probe", slow)
    sup, _ = supervisor()
    sup.tick()  # returns while the server still does not answer
    assert "ai_tools" not in json.loads(paths.state_json().read_text())
    sup.tools.refresh()
    gate.set()
    sup.tools._thread.join(5)
    sup.tick()
    assert json.loads(paths.state_json().read_text())["ai_tools"]["detected"] == ["local-ai"]
    assert calls == [URL]
    sup.tools._last -= tool_offer.SCAN_SECONDS
    sup.tools.refresh()
    sup.tools._thread.join(5)
    assert len(calls) == 2


def test_both_forms_have_the_picker():
    page = assets.page_source()
    assert 'id="addTool"' in page and 'id="newTool"' in page
    assert 'toolChoice("addTool")' in page and 'toolChoice("newTool")' in page
    assert assets.JS_PARTS.index("toolpick.js") < assets.JS_PARTS.index("main.js")
