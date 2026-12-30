"""`koi set tool` and `koi get tool` (T-502). The CLIs on PATH and the model server are always fakes."""
import builtins
import json
import sys

import pytest

from koi import cli, config as config_mod, first_tool, paths, settings


@pytest.fixture
def machine(monkeypatch):
    def have(*clis):
        monkeypatch.setattr(first_tool, "_which", lambda b: f"/bin/{b}" if b in clis else None)
    return have


@pytest.fixture
def terminal(monkeypatch):
    answers, asked = [], []

    def read(shown=""):
        asked.append(shown)
        return answers.pop(0) if answers else ""

    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(builtins, "input", read)
    return answers, asked


def tool(*argv):
    return cli.main(["set", "tool", *argv])


def saved():
    return config_mod.load_global().new_project_tool


@pytest.mark.parametrize("name, login", [
    ("claude", "`claude setup-token`"), ("codex", "`codex login`"), ("copilot", "COPILOT_GITHUB_TOKEN"),
    ("gemini", "GEMINI_API_KEY"),
    ("local-ai", "`koi set config local.model NAME --global`"),
])
def test_a_name_is_saved_with_its_login_step(terminal, capsys, name, login):
    assert tool(name) == 0
    assert saved() == name and terminal[1] == []
    assert login in capsys.readouterr().out


def test_the_printed_local_ai_command_works():
    assert cli.main(["set", "config", "local.model", "qwen", "--global"]) == 0
    assert config_mod.load_global().defaults["local"]["model"] == "qwen"


def test_several_names(capsys):
    assert tool("codex, claude") == 0
    out = capsys.readouterr().out
    assert saved() == "codex" and "KOI_TOOLS=codex,claude koi run image" in out
    assert "codex login" in out and "claude setup-token" in out


@pytest.mark.parametrize("names", ["bogus", "codex,bogus", ",", ""])
def test_unknown_or_empty_names_change_nothing(capsys, names):
    assert tool(names) == 1
    err = capsys.readouterr().err
    assert "claude, codex, copilot, gemini, local-ai" in err and "Traceback" not in err
    assert not paths.global_config().exists()


def test_enter_takes_the_detected_tool_and_it_asks_once(machine, terminal, capsys):
    machine("codex")
    assert tool() == 0
    assert saved() == "codex" and len(terminal[1]) == 1 and "new projects" in terminal[1][0]
    machine("claude")
    assert tool() == 0
    assert saved() == "codex" and len(terminal[1]) == 1
    assert "already set" in capsys.readouterr().out


@pytest.mark.parametrize("clis, shown, kept", [(("codex",), "codex", "codex"), (("claude", "codex"), "claude", "claude"),
                                               ((), "claude", "")])
def test_without_a_terminal_the_detected_default(machine, capsys, clis, shown, kept):
    machine(*clis)
    assert tool() == 0
    assert f"AI tool for new projects: {shown} (" in capsys.readouterr().out
    assert saved() == kept  # nothing found: left open, so a later run can ask


def test_no_input_never_asks(machine, terminal):
    machine("codex")
    assert cli.main(["--no-input", "set", "tool"]) == 0
    assert terminal[1] == [] and saved() == "codex"


def test_a_machine_with_projects_is_not_asked(machine, terminal, monkeypatch, capsys):
    machine("codex")
    monkeypatch.setattr(config_mod, "projects", lambda: ["demo"])
    assert tool() == 0
    assert terminal[1] == [] and saved() == "" and "koi set tool NAME" in capsys.readouterr().out


def test_api_billing_names_the_api_key(capsys):
    settings.set_value("global_default", None, "billing.mode", "api")
    assert tool("claude") == 0
    assert "ANTHROPIC_API_KEY" in capsys.readouterr().out


def test_an_unwritable_config_is_an_error_line_not_a_traceback(capsys, monkeypatch):
    def fail(*a, **k):
        raise PermissionError(13, "Permission denied", "koi.yaml")

    monkeypatch.setattr(settings, "set_value", fail)
    assert tool("codex") == 1
    assert "Permission denied" in capsys.readouterr().err


# ------------------------------------------------------------------ koi get tool
def test_get_tool_shows_the_saved_choice(capsys):
    tool("codex")
    capsys.readouterr()
    assert cli.main(["get", "tool"]) == 0
    out = capsys.readouterr().out
    assert "AI tool for new projects: codex" in out and "`codex login`" in out
    assert cli.main(["get", "tool", "-o", "id"]) == 0 and capsys.readouterr().out == "codex\n"
    assert cli.main(["get", "tool", "-o", "json"]) == 0
    row = json.loads(capsys.readouterr().out)
    assert row["tool"] == "codex" and "codex login" in row["login"]


def test_get_tool_never_asks_and_never_writes(machine, terminal, capsys):
    machine("codex")
    assert cli.main(["get", "tool"]) == 0
    assert "none chosen yet" in capsys.readouterr().out and terminal[1] == [] and saved() == ""
    assert not paths.global_config().exists() and not paths.secrets_env().exists()
    assert cli.main(["get", "tool", "-o", "id"]) == 0 and capsys.readouterr().out == ""
    assert cli.main(["get", "tool", "-o", "json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"tool": None, "login": None}
