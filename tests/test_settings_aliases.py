import pytest
import yaml

from koi import config as config_mod, paths, places, projects, settings, settings_aliases
from koi.web import api_settings


@pytest.fixture
def demo(repo):
    projects.init_project(repo, "demo")
    return "demo"


def write(name, repo, extra):
    paths.project_config(name).write_text(f"project: {{repo: '{repo}'}}\n{extra}")


def data(name):
    return yaml.safe_load(paths.project_config(name).read_text())


def test_fold_raw_new_name_wins_and_input_is_not_changed():
    raw = {"git": {"verify_command": "old", "check_command": "c"}, "commands": {"verify": "new"}}
    assert settings_aliases.fold_raw(raw)["commands"] == {"verify": "new", "check": "c"}
    assert raw["commands"] == {"verify": "new"}


def test_new_project_writes_commands(demo):
    assert "verify" in data(demo)["commands"]
    assert "verify_command" not in data(demo)["git"]


@pytest.mark.parametrize("extra", [
    "git: {verify_command: make v, check_command: make c}\n",
    "commands: {verify: make v, check: make c}\n",
    "git: {verify_command: x, check_command: y}\ncommands: {verify: make v, check: make c}\n",
])
def test_project_file_loads(demo, repo, extra):
    write(demo, repo, extra)
    g = config_mod.load(demo).git
    assert (g.verify_command, g.check_command) == ("make v", "make c")


def test_defaults_layer_and_project_precedence(demo, repo):
    paths.global_config().write_text("defaults:\n  git: {verify_command: machine, check_command: mc}\n")
    write(demo, repo, "")
    g = config_mod.load(demo).git
    assert (g.verify_command, g.check_command) == ("machine", "mc")
    paths.global_config().write_text("defaults:\n  commands: {verify: machine}\n")
    write(demo, repo, "git: {verify_command: mine}\n")
    assert config_mod.load(demo).git.verify_command == "mine"


def test_commands_must_be_a_mapping(demo, repo):
    write(demo, repo, "commands: pytest\n")
    with pytest.raises(ValueError, match="commands must be a mapping"):
        config_mod.load(demo)


def test_get_reads_either_name(demo, repo):
    write(demo, repo, "git: {verify_command: make v}\n")
    for key in ("git.verify_command", "commands.verify"):
        assert settings.get("project", demo, key)["value"] == "make v"
        assert settings.resolve(demo, key)["origin"] == "project"
    assert settings.read_path("project", demo, ["commands", "verify"]) == (True, "make v")


@pytest.mark.parametrize("key", ["git.check_command", "commands.check"])
def test_set_moves_the_key_and_leaves_no_empty_section(demo, repo, key):
    write(demo, repo, "git:\n  check_command: make old\n")
    settings.set_value("project", demo, key, "off")
    assert data(demo)["commands"] == {"check": "off"}
    assert "git" not in data(demo)


def test_reset_removes_both_names(demo, repo):
    write(demo, repo, "git:\n  push: false\n  verify_command: a\ncommands:\n  verify: b\n")
    settings.reset_to_default("project", demo, "git.verify_command")
    assert data(demo) == {"project": {"repo": str(repo)}, "git": {"push": False}}


def test_machine_wide_set_moves_the_key(demo):
    paths.global_config().write_text("defaults:\n  git:\n    verify_command: a\n")
    settings.set_value("global_default", None, "git.verify_command", "b")
    assert yaml.safe_load(paths.global_config().read_text()) == {"defaults": {"commands": {"verify": "b"}}}


def test_place(demo):
    for key in ("commands.check", "commands.verify"):
        assert settings.find(key).group == "commands"
        assert places.place_of(key, settings.find(key).group) == "commands"


@pytest.mark.parametrize("key", ["git.verify_command", "commands.verify"])
def test_web_save_and_reset_with_either_name(demo, key):
    api_settings.save_settings(demo, {"changes": {key: "make web"}})
    assert data(demo)["commands"]["verify"] == "make web"
    api_settings.save_settings(demo, {"reset": [key]})
    assert "commands" not in data(demo)
