"""Layout of the CLI: handlers live in koi/commands, koi.cli re-exports them."""
from __future__ import annotations

import importlib
import re
from pathlib import Path

import pytest

from koi import cli

LINE_GUIDE = 400
COMMANDS = Path(cli.__file__).parent / "commands"
MODULES = ["daemon", "tickets", "maintenance", "config_cmd", "parser", "cli_help", "argsets"]
TABLE_MODULES = ["get_cmd", "reports", "job_cmd", "todo_cmd", "answer_cmd", "drop_cmd", "ticket_set", "role_cmd", "rule_cmd", "workflow_cmd", "config_get", "project_get", "device_cmd"]  # the verb table finds their handlers, except `cmd_*`


@pytest.mark.parametrize("mod", [*MODULES, *TABLE_MODULES])
def test_module_exists_and_is_small(mod):
    f = COMMANDS / f"{mod}.py"
    assert f.is_file()
    assert len(f.read_text().splitlines()) <= LINE_GUIDE


@pytest.mark.parametrize("mod", MODULES)
def test_every_moved_handler_is_reexported(mod):
    m = importlib.import_module(f"koi.commands.{mod}")
    names = re.findall(r"^def (\w+)", (COMMANDS / f"{mod}.py").read_text(), re.M)
    assert names
    for n in names:
        assert getattr(cli, n) is getattr(m, n), n


@pytest.mark.parametrize("mod", TABLE_MODULES)
def test_the_other_handlers_of_a_table_module_are_reexported(mod):
    m = importlib.import_module(f"koi.commands.{mod}")
    for n in re.findall(r"^def (cmd_\w+)", (COMMANDS / f"{mod}.py").read_text(), re.M):
        assert getattr(cli, n) is getattr(m, n), n


def test_cli_patches_apply_to_cmd_down(monkeypatch, capsys):
    """Moved handlers look _pid_alive up on koi.cli at call time."""
    from koi import dashboard

    seen, stops = [], []
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: seen.append(1) or None)
    monkeypatch.setattr(dashboard, "stop", lambda: stops.append(1) or True)
    assert cli.cmd_down(None) == 0
    assert seen and stops == [1]
    assert "koi is not running" in capsys.readouterr().out


def test_cli_patches_apply_to_cmd_status(monkeypatch):
    """cmd_status looks _cfg up on koi.cli at call time."""

    class Stop(Exception):
        pass

    def boom(args):
        raise Stop

    monkeypatch.setattr(cli, "_cfg", boom)
    with pytest.raises(Stop):
        cli.cmd_status(type("A", (), {"project": None, "config": None})())


def test_cli_is_a_small_hub():
    assert len(Path(cli.__file__).read_text().splitlines()) <= LINE_GUIDE


def test_parser_names_are_reexported():
    from koi.commands import parser

    assert cli._build_parser is parser._build_parser
    assert cli._hint_for is parser._hint_for
