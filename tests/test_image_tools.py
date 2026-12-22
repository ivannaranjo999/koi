from __future__ import annotations

from types import SimpleNamespace

from koi import image_tools, lifecycle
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
    lifecycle._IMAGE_CACHE.clear()
    monkeypatch.setattr(image_tools, "load_configs", lambda: [cfg(fallback="codex")])
    built = []
    out = lifecycle.rebuild_stale_image("koi-agent:latest", _docker("claude"),
                                        lambda tag, browser, tools=None: built.append(tools) or 0)
    assert built == [["claude", "codex"]]
    assert "added codex" in out


def test_label_tool_not_configured_is_kept(monkeypatch):
    lifecycle._IMAGE_CACHE.clear()
    monkeypatch.setattr(image_tools, "load_configs", lambda: [cfg()])
    assert image_tools.configured_tools("claude,codex") == ["claude", "codex"]
    assert lifecycle.rebuild_stale_image("koi-agent:latest", _docker("claude,codex"), None).endswith("up to date")


def test_no_label_claude_only_is_up_to_date(monkeypatch):
    lifecycle._IMAGE_CACHE.clear()
    monkeypatch.setattr(image_tools, "load_configs", lambda: [cfg()])
    assert lifecycle.rebuild_stale_image("koi-agent:latest", _docker(""), None).endswith("up to date")
    assert lifecycle.image_state("koi-agent:latest", _docker(""))["missing_tools"] == []
