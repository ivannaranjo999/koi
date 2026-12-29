"""Layout of the CLI: handlers live in koi/commands."""
from __future__ import annotations

from pathlib import Path

import pytest

from koi import cli
from koi.commands import daemon

LINE_GUIDE = 400
COMMANDS = Path(cli.__file__).parent / "commands"
MODULES = ["daemon", "tickets", "todo_cmd", "reports", "maintenance", "config_cmd", "role_cmd", "workflow_cmd", "parser", "cli_help", "argsets"]


@pytest.mark.parametrize("mod", [*MODULES, "get_cmd"])  # the table finds the handlers of get_cmd
def test_module_exists_and_is_small(mod):
    f = COMMANDS / f"{mod}.py"
    assert f.is_file()
    assert len(f.read_text().splitlines()) <= LINE_GUIDE


def test_cli_patches_apply_to_cmd_down(monkeypatch, capsys):
    """Moved handlers look _pid_alive up on koi.cli at call time."""
    from koi import dashboard

    seen, stops = [], []
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: seen.append(1) or None)
    monkeypatch.setattr(dashboard, "stop", lambda: stops.append(1) or True)
    assert daemon.cmd_down(None) == 0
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
        daemon.cmd_status(type("A", (), {"project": None, "config": None})())


def test_cli_is_a_small_hub():
    assert len(Path(cli.__file__).read_text().splitlines()) <= LINE_GUIDE
