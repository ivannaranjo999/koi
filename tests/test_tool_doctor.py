"""`koi doctor` per-tool checks (no real docker: patched, or absent from PATH)."""

from __future__ import annotations

import subprocess
from types import SimpleNamespace

import pytest

from koi import doctor, lifecycle, tool_doctor
from koi.config import Config


@pytest.fixture
def cfg(repo, tmp_path, monkeypatch):
    for k in ("OPENAI_API_KEY", "CODEX_HOME"):
        monkeypatch.delenv(k, raising=False)
    d = tmp_path / "proj"
    d.mkdir()
    c = Config(name="p", repo=repo, dir=d)
    c.fallback_tool = "codex"
    return c


@pytest.fixture
def image_without_codex(monkeypatch):
    monkeypatch.setattr(doctor, "_run", lambda *a, **k: SimpleNamespace(returncode=1, stdout="", stderr=""))
    monkeypatch.setattr(lifecycle, "image_label", lambda *a, **k: "claude")


def named(cfg, name):
    (c,) = [c for c in tool_doctor.check_tools(cfg) if c.name.startswith(name)]
    return c


def test_fallback_is_listed(cfg):
    assert tool_doctor.tools_in_use(cfg)["codex"] == ["fallback"]
    assert doctor.tools_in_use is tool_doctor.tools_in_use and doctor.check_tools is tool_doctor.check_tools


def test_binary_missing_in_image_gives_build_command(cfg, image_without_codex):
    c = named(cfg, "codex binary")
    assert not c.ok and not c.required and "fallback" in c.detail
    assert "koi system image build --tools claude,codex" in c.fix


def test_login_from_api_key(cfg, image_without_codex, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "s3cr3t-value")
    c = named(cfg, "codex credential")
    assert c.ok and c.detail == "set (OPENAI_API_KEY)"
    assert "s3cr3t-value" not in "\n".join(x.line() for x in tool_doctor.check_tools(cfg))


def test_login_from_auth_file_or_missing(cfg, image_without_codex, monkeypatch, tmp_path):
    home = tmp_path / "home2"
    monkeypatch.setenv("HOME", str(home))
    c = named(cfg, "codex credential")
    assert not c.ok and not c.required and "fallback" in c.detail
    assert "codex login" in c.fix and "OPENAI_API_KEY" in c.fix
    (home / ".codex").mkdir(parents=True)
    (home / ".codex" / "auth.json").write_text("{}")
    c = named(cfg, "codex credential")
    assert c.ok and c.detail == "set (codex auth file)"


def test_docker_absent_still_reports(cfg, monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))  # no docker binary: image_label is not patched
    c = named(cfg, "codex binary")
    assert not c.ok and "koi system image build --tools claude,codex" in c.fix


def test_docker_timeout_still_reports(cfg, monkeypatch):
    def hang(cmd, *a, **k):
        raise subprocess.TimeoutExpired(cmd, k.get("timeout"))

    monkeypatch.setattr(subprocess, "run", hang)
    assert "--tools claude,codex" in named(cfg, "codex binary").fix
