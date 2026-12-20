"""Layout of the CLI: handlers live in koi/commands, koi.cli re-exports them."""
from __future__ import annotations

import importlib
import re
from pathlib import Path

import pytest

from koi import cli

LINE_GUIDE = 400
COMMANDS = Path(cli.__file__).parent / "commands"
MODULES = ["daemon", "tickets", "reports", "maintenance"]


@pytest.mark.parametrize("mod", MODULES)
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


def test_cli_patches_apply_to_moved_handlers(monkeypatch, capsys):
    """Moved handlers look _pid_alive up on koi.cli at call time."""
    seen = []
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: seen.append(1) or None)
    monkeypatch.setattr(cli, "_cfg", lambda args: (_ for _ in ()).throw(RuntimeError("cfg")))
    for fn in (cli.cmd_down,):
        try:
            fn(type("A", (), {"project": None, "config": None})())
        except Exception:
            pass
    assert seen
