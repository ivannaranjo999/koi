"""T-099: agent image tools (`koi system image build --tools`), stage tool via `koi workflow edit --stage --tool`,
project `tool` setting round trips (CLI and dashboard). No Docker: build commands are only constructed."""
import json

import pytest

from koi import agent_images, cli, config as config_mod, lifecycle, paths, projects, settings as settings_mod
from koi.runners import docker as docker_runner
from test_supervisor_web import call, home, web  # noqa: F401  (fixtures)


# ------------------------------------------------------------------ image
def test_default_build_command_unchanged():
    cmd = docker_runner.build_command("koi-agent:latest")
    assert cmd == ["docker", "build", "--label", f"koi.code={docker_runner.agent_image_hash()}",
                   "--label", "koi.browser=1", "--build-arg", "KOI_BROWSER=1", "-t", "koi-agent:latest", str(docker_runner.image_dir())]
    assert not any("KOI_TOOLS" in a for a in cmd)


def test_tools_add_build_arg_and_label():
    cmd = docker_runner.build_command("t", tools=["claude", "codex"])
    assert "KOI_TOOLS=claude,codex" in cmd and "koi.tools=claude,codex" in cmd
    assert cmd[cmd.index("KOI_TOOLS=claude,codex") - 1] == "--build-arg"
    assert cmd[-3:] == ["-t", "t", str(docker_runner.image_dir())]


def test_parse_tools():
    assert docker_runner.parse_tools(None) is None
    assert docker_runner.parse_tools("") is None
    assert docker_runner.parse_tools(" codex , claude,codex") == ["codex", "claude"]
    with pytest.raises(ValueError, match="unknown image tool 'gemini'"):
        docker_runner.parse_tools("claude,gemini")


def test_dockerfile_installs_only_listed_tools():
    text = (docker_runner.image_dir() / "Dockerfile").read_text()
    assert "ARG KOI_TOOLS=claude" in text
    assert '*,claude,*)' in text and '*,codex,*)' in text and "@openai/codex" in text


def _image_cli(monkeypatch, *argv):
    seen = []
    monkeypatch.setattr(docker_runner.subprocess, "call", lambda argv: seen.append(argv) or 0)
    monkeypatch.setattr(config_mod, "projects", lambda: [])
    code = cli.main(["image", "build", *argv])
    return code, seen


def test_cli_image_build_default_and_tools(monkeypatch):
    code, seen = _image_cli(monkeypatch)
    assert code == 0 and seen == [docker_runner.build_command("koi-agent:latest")]
    code, seen = _image_cli(monkeypatch, "--tools", "codex", "--tag", "mine:1")
    assert code == 0 and "KOI_TOOLS=codex" in seen[0] and "mine:1" in seen[0]


def test_cli_image_build_rejects_unknown_tool(monkeypatch):
    with pytest.raises(SystemExit, match="--tools: unknown image tool"):
        _image_cli(monkeypatch, "--tools", "nope")


class _Run:
    def __init__(self, labels):
        self.labels = labels

    def __call__(self, argv, **kw):
        import subprocess
        key = argv[4].split('"')[1]
        val = self.labels.get((argv[-1], key))
        return subprocess.CompletedProcess(argv, 0 if val is not None else 1, (val or "") + "\n", "")


def test_update_rebuild_keeps_tools(monkeypatch):
    monkeypatch.setattr(agent_images, "agent_images", lambda: ["a:1", "b:1", "user:1"])
    run = _Run({("a:1", "koi.code"): "old", ("a:1", "koi.tools"): "claude,codex",
                ("b:1", "koi.code"): "old", ("b:1", "koi.tools"): ""})  # user:1 has no label: never rebuilt
    built = []
    out = lifecycle.rebuild_agent_images(run=run, build=lambda t, **kw: built.append((t, kw)) or 0, say=lambda m: None)
    assert out == ["a:1", "b:1"]
    assert built == [("a:1", {"tools": ["claude", "codex"]}), ("b:1", {})]


# --------------------------------------------------------------- workflow
@pytest.fixture
def proj(repo, monkeypatch):
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    pdir = projects.init_project(repo, "demo")
    monkeypatch.chdir(repo)
    return config_mod.load(pdir.name)


def _wf(*argv):
    return cli.main(["-p", "demo", "--no-input", "workflow", *argv])


def test_stage_tool_set_show_and_reset(proj, capsys):
    assert _wf("edit", "--stage", "in_progress", "--tool", "codex") == 0
    assert config_mod.load("demo").workflow.get("in_progress").tool == "codex"
    capsys.readouterr()
    assert _wf("show") == 0
    out = capsys.readouterr().out
    assert "TOOL" in out and "codex" in out
    assert _wf("edit", "--stage", "in_progress", "--tool", "default") == 0
    assert config_mod.load("demo").workflow.get("in_progress").tool is None


def test_stage_tool_invalid_rejected_and_nothing_written(proj):
    f = paths.project_config(proj.name)
    before = f.read_text()
    with pytest.raises(SystemExit, match="unknown tool 'gpt'"):
        _wf("edit", "--stage", "in_progress", "--tool", "gpt")
    with pytest.raises(SystemExit, match="no stage 'nope'"):
        _wf("edit", "--stage", "nope", "--tool", "codex")
    with pytest.raises(SystemExit, match="needs a command"):  # validation from workflow.validate
        _wf("edit", "--stage", "in_progress", "--tool", "command")
    assert f.read_text() == before


def test_stage_and_tool_go_together(proj, capsys):
    with pytest.raises(SystemExit):
        _wf("edit", "--stage", "in_progress")
    with pytest.raises(SystemExit):
        _wf("show", "--tool", "codex")


def test_project_tool_setting_cli_round_trip(proj):
    assert cli.main(["-p", "demo", "--no-input", "config", "set", "tool", "codex"]) == 0
    assert config_mod.load("demo").tool == "codex"
    assert cli.main(["-p", "demo", "--no-input", "config", "set", "tool", "command"]) != 0  # stage-only
    assert config_mod.load("demo").tool == "codex"


# -------------------------------------------------------------- dashboard
def _post(web, path, body):
    status, text = call(web + path, body)
    return status, json.loads(text)


def test_web_tool_setting_round_trip_and_choices(web):
    S = "/api/projects/webby/settings"
    item = next(s for s in json.loads(call(web + S)[1])["settings"] if s["key"] == "tool")
    assert item["type"] == "enum" and "codex" in item["choices"] and "command" not in item["choices"]
    status, body = _post(web, S, {"changes": {"tool": "codex"}})
    assert status == 200, body
    assert next(s for s in json.loads(call(web + S)[1])["settings"] if s["key"] == "tool")["value"] == "codex"
    status, body = _post(web, S, {"changes": {"tool": "bogus"}})
    assert status == 400 and "tool" in body["errors"]


def test_web_workflow_offers_tools_and_rejects_unknown(web):
    W = "/api/projects/webby/workflow"
    d = json.loads(call(web + W)[1])
    assert "claude" in d["tools"] and "codex" in d["tools"] and "command" not in d["tools"]
    st = d["stages"]
    st[2]["tool"] = "codex"
    assert _post(web, W, {"stages": st})[0] == 200
    assert "tool: codex" in settings_mod.file_for("project", "webby").read_text()
    st[2]["tool"] = "bogus"
    status, body = _post(web, W, {"stages": st})
    assert status == 400 and "unknown tool" in json.dumps(body)
