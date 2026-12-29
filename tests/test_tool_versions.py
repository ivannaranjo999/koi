from __future__ import annotations

import io
import json
import re

import pytest

from koi import runner_doctor, tool_doctor, tool_versions
from koi.runners import docker as docker_runner
from koi.tool_versions import fetch as real_fetch  # conftest replaces it with a fake


def test_compare():
    n = tool_versions.newer
    assert n("2.1.400", "2.1.355") and n("2.10.0", "2.9.9") and n("1.0.0", "1.0.0-beta.1")
    assert not n("2.1.355", "2.1.355") and not n("2.1.355", "2.1.400")
    assert n("1.0.0", None) and n("1.0.0", "latest") and not n("latest", "1.0.0")
    assert tool_versions.find("codex-cli 0.60.1\n") == "0.60.1" and tool_versions.find("nope") is None


def test_every_image_tool_has_a_package_and_a_build_arg():
    text = (docker_runner.image_dir() / "Dockerfile").read_text()
    assert set(tool_versions.PACKAGES) == set(docker_runner.IMAGE_TOOLS)
    for tool, p in tool_versions.PACKAGES.items():
        assert re.search(rf"{re.escape(p.npm)}@\$\{{{p.build_arg}\}}", text) and tool_versions.pin(tool)


def test_build_command_names_and_labels_the_versions():
    cmd = docker_runner.build_command("t", True, ["claude"], {"claude": "2.1.400"})
    assert "CLAUDE_CODE_VERSION=2.1.400" in cmd and "koi.tool_versions=claude=2.1.400" in cmd
    assert tool_versions.parse_label("claude=2.1.400,codex=x,foo=1.2") == {"claude": "2.1.400"}
    assert tool_versions.parse_label(None) == {}


def test_fetch_asks_npm(monkeypatch):
    seen = []

    def reply(body):
        def urlopen(url, timeout):
            seen.append(url)
            if isinstance(body, Exception):
                raise body
            return io.BytesIO(body)
        monkeypatch.setattr(tool_versions.urllib.request, "urlopen", urlopen)
    reply(json.dumps({"version": "2.1.400"}).encode())
    assert real_fetch("claude") == "2.1.400"
    assert seen == ["https://registry.npmjs.org/@anthropic-ai%2Fclaude-code/latest"]
    for bad in (b"<html>", b"[]", b'{"version": "2.1; rm"}', OSError("offline")):
        reply(bad)
        assert real_fetch("claude") is None


@pytest.mark.parametrize("mode,newest,want", [
    ("latest", "2.1.400", "newer: 2.1.400 (koi updates weekly"), ("pinned", "2.1.400", "is pinned"),
    ("latest", "2.1.355", "; newest"), ("latest", None, "2.1.355 (Claude Code)")])
def test_doctor_shows_versions(cfg, monkeypatch, mode, newest, want):
    cfg.runner.tool_versions = mode
    monkeypatch.setattr(tool_doctor, "_image_label", lambda image, key: "claude,codex")
    monkeypatch.setattr(runner_doctor, "_claude_version",
                        lambda cmd, timeout=0: "2.1.355 (Claude Code)" if "claude" in cmd else None)
    monkeypatch.setattr(tool_versions, "newest", lambda tool: newest)
    claude, codex = tool_doctor.check_versions(cfg)
    assert claude.ok and claude.detail.endswith(want) or want in claude.detail
    assert codex.name == "codex version" and not codex.ok and not codex.required


def test_newest_is_cached_but_a_failure_is_not(monkeypatch):
    monkeypatch.setattr(tool_versions, "_CACHE", {})
    answers = [None, "1.0.0", "2.0.0"]
    monkeypatch.setattr(tool_versions, "fetch", lambda tool, timeout=0: answers.pop(0))
    assert [tool_versions.newest("claude") for _ in range(3)] == [None, "1.0.0", "1.0.0"]


def test_copilot_version_is_a_build_argument():
    assert tool_versions.pin("copilot") == "latest"
    assert "COPILOT_VERSION=1.2.3" in tool_versions.build_args({"copilot": "1.2.3"})
    assert tool_versions.parse_label("claude=2.1.400,copilot=1.2.3") == {"claude": "2.1.400", "copilot": "1.2.3"}
