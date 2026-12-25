from types import SimpleNamespace as NS

import pytest

from koi import fallback, settings


def cfg(**kw):
    base = dict(fallback_tool="codex", fallback_stages=["code"], fallback_max_complexity="small",
                models=NS(default_complexity="medium"))
    return NS(**{**base, **kw})


def ch(c=None, stage="code", meta=None, primary="claude", gate=True):
    return fallback.choose(c or cfg(), stage, {"complexity": "small"} if meta is None else meta, primary, gate)


def test_allowed():
    assert ch() == "codex"
    assert ch(stage=NS(id="code", tool=None, command=None)) == "codex"


@pytest.mark.parametrize("c,kw", [
    (cfg(fallback_tool=""), {}), (cfg(), {"primary": "codex"}), (cfg(), {"gate": False}),
    (cfg(), {"stage": "review"}), (cfg(fallback_stages=[]), {}),
    (cfg(), {"meta": {"risk": "sensitive", "complexity": "small"}}),
    (cfg(), {"meta": {"complexity": "medium"}}), (cfg(), {"meta": {}}),
    (cfg(), {"stage": NS(id="code", tool="command", command="make")}),
])
def test_none(c, kw):
    assert ch(c, **kw) is None


def test_cap_medium():
    assert ch(cfg(fallback_max_complexity="medium"), meta={"complexity": "medium"}) == "codex"
    assert ch(cfg(fallback_max_complexity="medium"), meta={"complexity": "large"}) is None


def test_settings_registered():
    assert settings.find("fallback_tool").choices == ("", "claude", "codex", "copilot", "gemini", "local-ai")
    with pytest.raises(ValueError):
        settings.validate(settings.find("fallback_tool"), "nope")
    assert settings.validate(settings.find("fallback_stages"), ["a"]) == ["a"]
    assert settings.find("fallback_max_complexity").default == "small"
