"""Project tools: what a project declares in `project_tools` of its own file so that its agents' image can have it (pure).

koi has no list of allowed tools. A project tool is a name, install lines (shell, run as root in the image build), a check
command and an optional note for agents. The key is read from the project's own file only, never from `defaults:`.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any

KEY = "project_tools"
FIELDS = ("name", "install", "check", "note")
MAX_TOOLS, MAX_LINES = 20, 30
MAX_NAME, MAX_LINE, MAX_CHECK, MAX_NOTE = 40, 1000, 500, 200
_NAME = re.compile(r"[a-z0-9][a-z0-9._-]*")


class BadProjectTools(ValueError):
    """A project file declares something wrong; `koi` prints the sentence without a traceback."""


@dataclass(frozen=True)
class ProjectTool:
    name: str
    install: tuple[str, ...]  # shell lines, in the order they run
    check: str  # a command that succeeds when the tool works
    note: str = ""  # one line for agents

    def data(self) -> dict:
        """As written in the project file, and as `-o json` prints it."""
        row = {"name": self.name, "install": list(self.install), "check": self.check}
        return {**row, "note": self.note} if self.note else row


def _text(value: Any, what: str, limit: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{what} must be a line of text")
    if any(ord(c) < 32 and c != "\t" or c in "\x7f\x85\u2028\u2029" for c in value):
        raise ValueError(f"{what} must be one line without control characters")
    if len(value) > limit:
        raise ValueError(f"{what} is longer than {limit} characters")
    return value.strip()


def _tool(raw: Any, number: int) -> ProjectTool:
    if not isinstance(raw, dict):
        raise ValueError(f"{KEY}: entry {number} must be a mapping with {', '.join(FIELDS)}")
    name = raw.get("name")
    if not isinstance(name, str) or len(name) > MAX_NAME or not _NAME.fullmatch(name):
        raise ValueError(f"{KEY}: entry {number} needs a name of lower case letters, digits, `.`, `_` and `-` "
                         f"that starts with a letter or digit, at most {MAX_NAME} characters (got {name!r})")
    where = f"{KEY}: tool {name}:"
    unknown = [str(k) for k in raw if k not in FIELDS]
    if unknown:
        raise ValueError(f"{where} unknown key {', '.join(unknown)} (it has {', '.join(FIELDS)})")
    install = raw.get("install")
    if not isinstance(install, list) or not install:
        raise ValueError(f"{where} install must be a list of shell lines")
    if len(install) > MAX_LINES:
        raise ValueError(f"{where} install has more than {MAX_LINES} lines")
    lines = tuple(_text(line, f"{where} install line {i}", MAX_LINE) for i, line in enumerate(install, 1))
    if any(line.endswith("\\") for line in lines):
        raise ValueError(f"{where} an install line must not end with a backslash (write the command as one line)")
    note = raw.get("note")
    return ProjectTool(name, lines, _text(raw.get("check"), f"{where} check", MAX_CHECK),
                       "" if note in (None, "") else _text(note, f"{where} note", MAX_NOTE))


def parse(raw: Any) -> list[ProjectTool]:
    """The value of `project_tools`; ValueError with one sentence for the first thing wrong."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError(f"{KEY} must be a list of tools ({', '.join(FIELDS)})")
    if len(raw) > MAX_TOOLS:
        raise ValueError(f"{KEY} has more than {MAX_TOOLS} tools")
    tools = [_tool(entry, i) for i, entry in enumerate(raw, 1)]
    names = [t.name for t in tools]
    if twice := next((n for n in names if names.count(n) > 1), None):
        raise ValueError(f"{KEY}: tool {twice} is declared twice")
    return tools


def for_project(project: str, own: dict) -> list[ProjectTool]:
    """The tools in the project's own yaml (`own`), never those of the machine-wide defaults."""
    try:
        return parse(own.get(KEY))
    except ValueError as e:
        raise BadProjectTools(f"project {project}: {e}") from None


def digest(tools: list[ProjectTool]) -> str:
    """A stable hash of exactly what would run, in order; an approval holds only for it. Notes do not run."""
    steps = [[t.name, list(t.install), t.check] for t in tools]
    return hashlib.sha256(json.dumps(steps, ensure_ascii=True, separators=(",", ":")).encode()).hexdigest()
