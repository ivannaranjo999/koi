from types import SimpleNamespace as NS

import pytest

from koi import fallback, settings, workflow


def cfg(**kw):
    base = dict(fallback_tool="codex", models=NS())
    return NS(**{**base, **kw})


def ch(c=None, stage="code", meta=None, primary="claude", gate=True):
    return fallback.choose(c or cfg(), stage, {"complexity": "small"} if meta is None else meta, primary, gate)


def test_allowed():
    assert ch() == "codex"
    assert ch(stage=NS(id="code", tool=None, command=None)) == "codex"


@pytest.mark.parametrize("name", ["default", "design"])
def test_every_agent_stage_may_fall_back(name):
    stages = [s for s in workflow.preset(name).stages if s.kind == "agent" and not s.command]
    assert len(stages) >= 2 and all(ch(stage=s) == "codex" for s in stages)


@pytest.mark.parametrize("c,kw", [
    (cfg(fallback_tool=""), {}), (cfg(), {"primary": "codex"}), (cfg(), {"gate": False}),
    (cfg(), {"meta": {"risk": "sensitive", "complexity": "small"}}),
    (cfg(), {"meta": {"complexity": "medium"}}), (cfg(), {"meta": {"complexity": "large"}}), (cfg(), {"meta": {}}),
    (cfg(), {"stage": NS(id="code", tool="command", command="make")}),
])
def test_none(c, kw):
    assert ch(c, **kw) is None


def test_settings_registered():
    assert settings.find("fallback_tool").choices == ("", "claude", "codex", "copilot", "gemini", "local-ai")
    with pytest.raises(ValueError):
        settings.validate(settings.find("fallback_tool"), "nope")
