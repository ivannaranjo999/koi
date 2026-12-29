from __future__ import annotations

from types import SimpleNamespace

import pytest

from koi import agent_images, cli, image_tools, settings
from koi.runners import docker as docker_runner


def cfg(tool="claude", fallback="", stages=(), enabled=True):
    return SimpleNamespace(tool=tool, fallback_tool=fallback, enabled=enabled,
                           workflow=SimpleNamespace(stages=[SimpleNamespace(tool=t) for t in stages]))


def test_tools_for_reads_tool_fallback_and_stages():
    assert image_tools.tools_for(cfg()) == ["claude"]
    assert image_tools.tools_for(cfg(fallback="codex")) == ["claude", "codex"]
    assert image_tools.tools_for(cfg(stages=["command", "human", None, "bogus", "codex"])) == ["claude", "codex"]


def test_needed_keeps_label_and_skips_disabled():
    assert image_tools.needed_tools([cfg()], "claude,codex") == ["claude", "codex"]  # never dropped
    assert image_tools.needed_tools([cfg(fallback="codex", enabled=False)], None) == ["claude"]
    assert image_tools.needed_tools([], "weird") == ["claude"]  # unknown label: claude only


def test_missing_and_hint():
    assert image_tools.missing_tools(None, ["claude", "codex"]) == ["codex"]
    assert image_tools.missing_tools("claude,codex", ["claude", "codex"]) == []
    assert image_tools.build_hint(["claude", "codex"]) == "koi system image build --tools claude,codex"
    assert "codex" in image_tools.missing_text(["codex"], ["claude", "codex"])


def _docker(label_tools):
    code = docker_runner.agent_image_hash()

    def run(cmd, **kw):
        if cmd[:2] == ["docker", "info"]:
            return SimpleNamespace(returncode=0, stdout="")
        if cmd[:3] == ["docker", "image", "inspect"]:
            if "koi.tools" in cmd[4]:
                return SimpleNamespace(returncode=0, stdout=label_tools)
            return SimpleNamespace(returncode=0, stdout=f"{code}|1|sha")
        return SimpleNamespace(returncode=0, stdout="")
    return run


def test_fallback_codex_rebuilds_current_image_with_both(monkeypatch):
    agent_images._IMAGE_CACHE.clear()
    monkeypatch.setattr(image_tools, "load_configs", lambda: [cfg(fallback="codex")])
    built = []
    out = agent_images.rebuild_stale_image("koi-agent:latest", _docker("claude"),
                                        lambda tag, browser, tools=None: built.append(tools) or 0)
    assert built == [["claude", "codex"]]
    assert "added codex" in out


def test_label_tool_not_configured_is_kept(monkeypatch):
    agent_images._IMAGE_CACHE.clear()
    monkeypatch.setattr(image_tools, "load_configs", lambda: [cfg()])
    assert image_tools.configured_tools("claude,codex") == ["claude", "codex"]
    assert agent_images.rebuild_stale_image("koi-agent:latest", _docker("claude,codex"), None).endswith("up to date")


def test_no_label_claude_only_is_up_to_date(monkeypatch):
    agent_images._IMAGE_CACHE.clear()
    monkeypatch.setattr(image_tools, "load_configs", lambda: [cfg()])
    assert agent_images.rebuild_stale_image("koi-agent:latest", _docker(""), None).endswith("up to date")
    assert agent_images.image_state("koi-agent:latest", _docker(""))["missing_tools"] == []


@pytest.mark.parametrize("label, chosen, cfgs, tools", [
    (None, ["codex"], [], ["codex"]),                       # no image: only what was chosen
    (None, ["local-ai"], [], ["codex"]),
    (None, [], [], ["claude"]),
    (None, ["codex"], [cfg()], ["claude", "codex"]),        # and what the projects need
    (None, ["codex"], [cfg(enabled=False)], ["codex"]),
    ("", ["codex"], [], ["claude", "codex"]),               # an old image without the label has claude
    ("claude,codex", ["codex"], [], ["claude", "codex"]),   # never dropped
    ("codex", [], [], ["codex"]),
])
def test_build_tools(monkeypatch, label, chosen, cfgs, tools):
    monkeypatch.setattr(image_tools, "load_configs", lambda: cfgs)
    assert image_tools.build_tools(label, chosen) == tools


@pytest.mark.parametrize("variable, saved, label, kw", [
    ("codex", "codex", None, {"tools": ["codex"]}),
    ("codex,claude", "codex", None, {"tools": ["claude", "codex"]}),
    ("", "codex", None, {"tools": ["codex"]}),
    ("", "", None, {}),        # the same call as before
    ("", "claude", None, {}),
    ("codex", "codex", "claude", {"tools": ["claude", "codex"]}),
])
def test_image_build_uses_the_chosen_tools(monkeypatch, variable, saved, label, kw):
    monkeypatch.setenv("KOI_TOOLS", variable)
    if saved:
        settings.set_value("global", None, "new_project_tool", saved)
    monkeypatch.setattr(agent_images, "image_label", lambda *a, **k: label)
    monkeypatch.setattr(agent_images, "kept_versions", lambda *a: {})
    built = []
    monkeypatch.setattr(docker_runner, "build_image", lambda tag, browser, **k: built.append(k) or 0)
    assert cli.main(["system", "image", "build"]) == 0
    assert built == [kw]


def test_a_wrong_variable_is_an_error(monkeypatch):
    monkeypatch.setenv("KOI_TOOLS", "bogus")
    with pytest.raises(SystemExit, match="KOI_TOOLS: unknown AI tool 'bogus'"):
        cli.main(["system", "image", "build"])


def test_configured_tools_without_a_label_keeps_claude(monkeypatch):
    monkeypatch.setattr(image_tools, "load_configs", lambda: [cfg("codex")])
    assert image_tools.configured_tools() == ["claude", "codex"]  # kAI's base image relies on it
