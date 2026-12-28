"""`commands.verify` as a setting, and the setting names of older koi versions that are ordinary unknown keys (T-586)."""

import pytest
import yaml

from conftest import settle
from koi import cli, config as config_mod, paths, places, projects, settings
from test_merge_queue import _engine, _ready, _ticket
from test_merge_verifies import _landed, _watch


@pytest.fixture
def demo(repo):
    projects.init_project(repo, "demo")
    return "demo"


def write(name, repo, extra):
    paths.project_config(name).write_text(f"project: {{repo: '{repo}'}}\n{extra}")


def data(name):
    return yaml.safe_load(paths.project_config(name).read_text())


# ------------------------------------------------------------------ commands.verify
def test_new_project_writes_commands(demo):
    assert "verify" in data(demo)["commands"]
    assert "verify_command" not in data(demo)["git"]


def test_project_beats_machine_wide_beats_unset(demo, repo):
    write(demo, repo, "")
    assert config_mod.load(demo).commands.verify is None
    paths.global_config().write_text("defaults:\n  commands: {verify: machine}\n")
    assert config_mod.load(demo).commands.verify == "machine"
    assert settings.resolve(demo, "commands.verify")["origin"] == "machine-wide"
    write(demo, repo, "commands: {verify: mine}\n")
    assert config_mod.load(demo).commands.verify == "mine"
    assert settings.resolve(demo, "commands.verify")["origin"] == "project"
    assert settings.read_path("project", demo, ["commands", "verify"]) == (True, "mine")


@pytest.mark.parametrize("raw", ["pytest", "[pytest]", "''", "false"])
def test_commands_must_be_a_mapping(demo, repo, raw):
    write(demo, repo, f"commands: {raw}\n")
    with pytest.raises(ValueError, match="commands must be a mapping"):
        config_mod.load(demo)


def test_an_empty_commands_section_loads(demo, repo):
    write(demo, repo, "commands:\n")
    assert config_mod.load(demo).commands.verify is None


def test_a_typo_in_commands_is_an_error(demo, repo):
    write(demo, repo, "commands: {verfy: make v}\n")
    with pytest.raises(ValueError, match="unknown CommandsConfig keys: verfy"):
        config_mod.load(demo)


def test_reset_leaves_no_empty_section(demo, repo):
    write(demo, repo, "git:\n  push: false\ncommands:\n  verify: b\n")
    settings.reset_to_default("project", demo, "commands.verify")
    assert data(demo) == {"project": {"repo": str(repo)}, "git": {"push": False}}


def test_reset_keeps_the_deploys(demo, repo):
    write(demo, repo, "commands:\n  verify: b\n  deploy: {dev: {run: ./d.sh}}\n")
    settings.reset_to_default("project", demo, "commands.verify")
    assert data(demo)["commands"] == {"deploy": {"dev": {"run": "./d.sh"}}}
    assert list(config_mod.load(demo).deploy) == ["dev"]


def test_machine_wide_set_and_reset(demo):
    settings.set_value("global_default", None, "commands.verify", "b")
    assert yaml.safe_load(paths.global_config().read_text())["defaults"] == {"commands": {"verify": "b"}}
    settings.reset_to_default("global_default", None, "commands.verify")
    assert "defaults" not in (yaml.safe_load(paths.global_config().read_text()) or {})


def test_place(demo):
    assert settings.find("commands.verify").group == "commands"
    assert places.place_of("commands.verify", "commands") == "commands"


@pytest.mark.parametrize("machine, own, runs", [
    ("make machine", "make mine", "make mine"), ("make machine", None, "make machine"), (None, None, None)])
def test_a_merge_runs_the_verify_command_of_the_files(cfg, demo, repo, machine, own, runs):
    e, _ = _engine(cfg)
    if machine:
        paths.global_config().write_text(f"defaults:\n  commands: {{verify: {machine}}}\n")
    write(demo, repo, f"commands: {{verify: {own}}}\n" if own else "")
    e.cfg.commands = config_mod.load(demo).commands
    seen, before, tid = _watch(e), _landed(cfg), _ticket(e)
    _ready(e, tid)
    settle(e)
    assert [s[0] for s in seen] == ([runs] if runs else [])
    assert e.board.get(tid).status == "done" and _landed(cfg) != before


# ------------------------------------------------------------------ names of older versions
@pytest.mark.parametrize("extra, error", [
    ("git: {verify_command: make v}\n", "unknown GitConfig keys: verify_command"),
    ("git: {base_branch: trunk}\n", "unknown GitConfig keys: base_branch"),
    ("billing: {pace_margin_week: 0.05}\n", "unknown BillingConfig keys: pace_margin_week"),
])
def test_an_old_name_in_a_file_is_an_unknown_key(demo, repo, extra, error):
    write(demo, repo, extra)
    with pytest.raises(ValueError, match=error):
        config_mod.load(demo)
    write(demo, repo, "")
    paths.global_config().write_text(yaml.safe_dump({"defaults": yaml.safe_load(extra)}))
    with pytest.raises(ValueError, match=error):
        config_mod.load(demo)


def test_a_top_level_max_parallel_is_an_unknown_key(demo):
    paths.global_config().write_text("max_parallel: 4\n")
    with pytest.raises(ValueError, match="unknown GlobalConfig keys: max_parallel"):
        config_mod.load_global()


@pytest.mark.parametrize("key", ["git.verify_command", "git.base_branch", "billing.pace_margin_week", "max_parallel"])
def test_koi_config_does_not_know_an_old_name(demo, capsys, key):
    with pytest.raises(ValueError, match="unknown setting"):
        settings.find(key)
    assert cli.main(["-p", demo, "config", "get", key]) != 0
    assert f"unknown setting '{key}'" in capsys.readouterr().err
