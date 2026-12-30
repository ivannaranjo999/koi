"""Write and refresh kAI's home, ~/.koi/kai: the brief, the Claude Code settings and the first-start state.

Only the files named here are touched; chat history and anything the user adds stay. kAI itself can write
into this folder, so a symlinked folder is refused and symlinked files are never written through.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from koi import config as config_mod
from koi import filewrite, paths
from koi.kai import inside, permissions
from koi.things import markdown

PACKAGE = Path(__file__).resolve().parent.parent
BRIEF = Path(__file__).resolve().parent / "brief.md"


@dataclass
class HomeResult:
    home: Path
    written: list[Path] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def docs_dir() -> Path:
    """koi's user docs: package data (in a checkout, a link to the repository's docs/)."""
    return (PACKAGE / "docs").resolve()


def _repo_of(name: str) -> str:
    try:
        return f"`{config_mod.load(name, with_secrets=False).repo}`"
    except Exception:  # noqa: BLE001 - one broken project file must not stop kAI
        return "(its settings file does not load)"


def brief_text(projects: list[str]) -> str:
    """The brief with the projects, and with what works in the container and what does not, from the verb table."""
    listed = "\n".join(f"- {n}: {_repo_of(n)}" for n in projects) or "- no project yet"
    alone = "- " + ", ".join(f"`koi {c}`" for c in sorted(inside.HOST))
    parts = {"{{things}}": markdown.kai_things(), "{{host}}": f"{alone}\n{markdown.host_only()}", "{{projects}}": listed}
    text = BRIEF.read_text()
    for mark, part in parts.items():
        text = text.replace(mark, part)
    return text


def _read(path: Path) -> str | None:
    try:
        return None if path.is_symlink() else path.read_text()
    except (FileNotFoundError, UnicodeDecodeError):
        return None


def _write(result: HomeResult, path: Path, text: str) -> None:
    if _read(path) != text:
        filewrite.atomic_write(path, text, mode=0o600)
        result.written.append(path)


def _private_dir(path: Path) -> None:
    if path.is_symlink():
        raise ValueError(f"{path} is a symlink; remove it (koi writes only into a real folder)")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path, 0o700)


def ensure_home(credential: bool = True) -> HomeResult:
    """Create or refresh ~/.koi/kai. A second call with nothing new writes nothing. Without a `credential` Claude Code's
    welcome is not skipped: it is where the human logs in."""
    home = paths.kai_home()
    claude = home / ".claude"
    for folder in (home, claude):
        _private_dir(folder)
    result = HomeResult(home)
    projects = config_mod.projects()
    brief = brief_text(projects)
    _write(result, home / "CLAUDE.md", brief)  # the design's place
    _write(result, claude / "CLAUDE.md", brief)  # what Claude Code reads: the user memory of HOME=kai/

    settings, record = claude / "settings.json", claude / "koi-rules.json"
    current = _read(settings)
    unreadable = current is None and os.path.lexists(settings)
    merged = None if unreadable else permissions.merge(current, _read(record), projects)
    if merged is None:
        result.warnings.append(f"{settings} is not a JSON settings file koi can merge into; it was left as it is")
    else:
        _write(result, settings, merged[0])
        _write(result, record, merged[1])

    state = home / ".claude.json"
    if credential and not os.path.lexists(state):  # Claude Code's own file from the first start on
        _write(result, state, json.dumps({"hasCompletedOnboarding": True}) + "\n")
    return result
