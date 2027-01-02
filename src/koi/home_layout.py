"""What belongs at the top of ~/.koi: its README.md and the items `koi doctor` does not know.

The paths themselves are in paths.py."""

from __future__ import annotations

from pathlib import Path

from koi import paths

RESERVED = {"config", "projects", "state", "venv", "kai", "removed", "README.md"}

README = """\
# ~/.koi

koi keeps everything here (set KOI_HOME to use another directory).

- config/            settings you may edit: koi.yaml, secrets.env (shared secrets, mode 600),
                     projects/<n>.yaml and projects/<n>.env (per project)
- projects/<n>/      what you read: board/ (tickets, handoffs), brain/, roles/ (prompt overrides)
- state/             what koi writes: koi.db, state.json, koi.pid, install.json, requests/,
                     logs/koi.log, projects/<n>/{koi.db,runs/}
- venv/              private Python environment, only when install.sh needed one

Deleting state/ loses run history and costs, never your tickets or settings.
"""


def write_readme() -> None:
    """Write ~/.koi/README.md, or refresh it when its text is not today's."""
    home = paths.home()
    f = home / "README.md"
    try:
        if f.is_file() and f.read_text() == README:
            return
        home.mkdir(parents=True, exist_ok=True)
        f.write_text(README)
    except OSError:
        pass  # a read-only home must not stop koi


def unknown_leftovers(home: Path | None = None) -> list[tuple[str, str]]:
    """(name, suggested fix) of the items in ~/.koi that are not in RESERVED (for `koi doctor`)."""
    home = home or paths.home()
    if not home.is_dir():
        return []
    return [(e.name, "move into projects/<name>/ or delete if unused")
            for e in sorted(home.iterdir()) if e.name not in RESERVED]
