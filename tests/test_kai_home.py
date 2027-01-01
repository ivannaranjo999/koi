"""kAI's home (~/.koi/kai): files, merge rules, pre-approved commands and the kai.model setting."""
from __future__ import annotations

import json
import re
import shlex
import stat

import pytest

from koi import cli, config as config_mod, kai, paths, settings
from koi.kai import home as home_mod
from koi.kai import permissions

CHANGING = {"set", "reset", "preset", "unset", "edit", "add", "rm", "idea", "retry", "done", "apply", "release", "up", "down"}


def _project(name: str, repo: str) -> None:
    paths.projects_config_dir().mkdir(parents=True, exist_ok=True)
    paths.project_config(name).write_text(f"project: {{name: {name}, repo: {repo}}}\n")


def _settings() -> dict:
    return json.loads((paths.kai_home() / ".claude" / "settings.json").read_text())


def _snapshot() -> dict:
    return {p: (p.read_text(), p.stat().st_mtime_ns) for p in paths.kai_home().rglob("*") if p.is_file()}


def test_creates_every_file_and_is_idempotent():
    _project("demo", "/code/demo")
    result = home_mod.ensure_home()
    home = paths.kai_home()
    assert home == paths.home() / "kai" and stat.S_IMODE(home.stat().st_mode) == 0o700
    names = {str(p.relative_to(home)) for p in result.written}
    assert names == {"CLAUDE.md", ".claude/CLAUDE.md", ".claude/settings.json", ".claude/koi-rules.json", ".claude.json"}
    brief = (home / "CLAUDE.md").read_text()
    assert brief.startswith("koi rewrites this file") and "- demo: `/code/demo`" in brief
    assert (home / ".claude" / "CLAUDE.md").read_text() == brief
    assert json.loads((home / ".claude.json").read_text()) == {"hasCompletedOnboarding": True}
    assert "defaultMode" not in _settings()["permissions"]
    before = _snapshot()
    assert home_mod.ensure_home().written == [] and _snapshot() == before


def test_refresh_keeps_what_the_user_has():
    _project("demo", "/code/demo")
    home_mod.ensure_home()
    home = paths.kai_home()
    data = _settings()
    data["permissions"]["allow"].append("Bash(git log:*)")
    data["theme"] = "dark"
    (home / ".claude" / "settings.json").write_text(json.dumps(data))
    (home / ".claude.json").write_text('{"mine": 1}')
    history = home / ".claude" / "projects" / "x" / "chat.jsonl"
    history.parent.mkdir(parents=True)
    history.write_text("hello")
    (home / "CLAUDE.md").write_text("old brief")
    paths.project_config("demo").unlink()
    _project("other", "/code/other")

    home_mod.ensure_home()
    allow = _settings()["permissions"]["allow"]
    assert "Bash(git log:*)" in allow and _settings()["theme"] == "dark"
    assert "Bash(koi -p other status:*)" in allow
    assert not [r for r in allow if " -p demo " in r]  # a removed project's rules go away
    assert len(allow) == len(set(allow))
    assert (home / ".claude.json").read_text() == '{"mine": 1}'
    assert history.read_text() == "hello"
    assert "- other: `/code/other`" in (home / "CLAUDE.md").read_text()


@pytest.mark.parametrize("broken", ["{not json", "[1]", '{"permissions": {"allow": "x"}}'])
def test_unreadable_settings_are_left_alone(broken):
    home_mod.ensure_home()
    path = paths.kai_home() / ".claude" / "settings.json"
    path.write_text(broken)
    result = home_mod.ensure_home()
    assert path.read_text() == broken and "settings.json" in result.warnings[0]


def test_symlinks_are_not_followed(tmp_path):
    home_mod.ensure_home()
    home = paths.kai_home()
    outside = tmp_path / "outside"
    outside.write_text("keep")
    (home / "CLAUDE.md").unlink()
    (home / "CLAUDE.md").symlink_to(outside)
    home_mod.ensure_home()
    assert outside.read_text() == "keep" and not (home / "CLAUDE.md").is_symlink()
    (home / ".claude").rename(tmp_path / "moved")
    (home / ".claude").symlink_to(tmp_path / "moved")
    with pytest.raises(ValueError, match="symlink"):
        home_mod.ensure_home()


def test_secret_files_are_denied():
    deny = permissions.deny_rules()
    assert f"Read(/{paths.secrets_env()})" in deny
    assert f"Read(/{paths.projects_config_dir()}/*.env)" in deny
    assert all(r.startswith("Read(//") for r in deny)


def test_pre_approved_commands_parse_and_change_nothing():
    rules = permissions.allow_rules(["demo", "bad name*"])
    assert not [r for r in rules if "bad" in r or "*)" in r.replace(":*)", "")]
    for rule in rules:
        command = re.fullmatch(r"Bash\(koi (.+?)(:\*)?\)", rule).group(1)
        words = shlex.split(command)
        if words == ["-h"]:
            continue
        args = cli.parse(words)
        assert args.fn
        verbs = words[2:] if words[0] == "-p" else words
        assert not CHANGING & set(verbs), rule


def test_brief_names_only_commands_that_parse():
    values = {"VERB": "get", "THING": "tickets", "[NAME]": "T-3", "[ITEM]": "G1", "STAGE": "review", "ROLE": "tester", "NAME": "demo", "KEY": "dashboard_port", "VALUE": "5", "PATH": "/tmp/x", "PRESET": "default", "COMMAND": "status"}
    found = re.findall(r"`(koi [^`]+)`", kai.home.brief_text(["demo"]))
    assert len(found) > 20
    for command in found:
        words = [values.get(w, w) for w in shlex.split(command.replace("...", "x"))[1:]]
        try:
            cli.parse(words)
        except SystemExit as e:
            assert e.code == 0, command  # -h exits 0


def test_kai_model_setting():
    assert config_mod.load_global().kai.model == "opus"
    settings.set_value("global", None, "kai.model", "sonnet")
    assert config_mod.load_global().kai.model == "sonnet"
    assert settings.get("global", None, "kai.model")["value"] == "sonnet"
    for bad in ("two words", ""):
        with pytest.raises(ValueError, match="kai.model"):
            settings.set_value("global", None, "kai.model", bad)
    assert config_mod.load_global().kai.model == "sonnet"
    settings.reset_to_default("global", None, "kai.model")
    assert config_mod.load_global().kai.model == "opus"


@pytest.mark.parametrize("text", ["", "kai:\n", "backup_secrets: false\n"])
def test_config_without_kai_section(text):
    paths.config_dir().mkdir(parents=True, exist_ok=True)
    paths.global_config().write_text(text)
    assert config_mod.load_global().kai.model == "opus"


def test_docs_dir_has_the_docs():
    assert (home_mod.docs_dir() / "kai.md").is_file()
