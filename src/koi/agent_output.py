"""Checks of files an agent wrote, before koi acts on them (T-376). Pure functions, no engine import."""
from __future__ import annotations

from pathlib import Path

import yaml

from koi import board


def check_tickets(out: Path) -> str | None:
    """None when every `out/tickets/*.md` reads; else `<file> line N: <why>` for the first that does not."""
    for path in sorted((out / "tickets").glob("*.md")):
        try:
            board.parse(path.read_text())
        except (yaml.YAMLError, ValueError) as e:
            return f"out/tickets/{path.name} {board._broken_from(path, e).describe().replace('broken: ' + path.name, '').lstrip(', ')}"
        except OSError:
            continue
    return None
