"""Project tools: what a project declares in `project_tools` of its own file so that its agents' image can have it (pure).

koi has no list of allowed tools. A project tool is a name, install lines (shell, run as root in the image build), a check
command and, if it needs them, a note for agents, files of the person (`koi.tool_files`) and names of secrets
(`koi.tool_secrets`). The key is read from the project's own file only, never from `defaults:`.
`steps` are the lines of the project's Dockerfile (`koi.project_image`) that install them.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any

KEY = "project_tools"
FIELDS = ("name", "install", "check", "note", "files", "secrets")
MAX_TOOLS, MAX_LINES, MAX_PATHS, MAX_SECRETS = 20, 30, 20, 10
MAX_NAME, MAX_LINE, MAX_CHECK, MAX_NOTE = 40, 1000, 500, 200
CHECKS = "koi.project-tools"  # label: {name: check}, so that a rebuild needs only the Dockerfile
APPROVED = "project_tools_approved"  # state key: the digest a person said yes to
FILES_AT, SECRETS_AT = "/koi-files", "/run/secrets"  # where an install line finds them
_NAME = re.compile(r"[a-z0-9][a-z0-9._-]*")
_SECRET = re.compile(r"[A-Z][A-Z0-9_]{0,99}")  # upper case only: it catches most values typed where a name belongs
_MOUNTS = re.compile(r"^RUN((?: --\S+)+) ", re.MULTILINE)


class BadProjectTools(ValueError):
    """A project file declares something wrong; `koi` prints the sentence without a traceback."""


@dataclass(frozen=True)
class ProjectTool:
    name: str
    install: tuple[str, ...]  # shell lines, in the order they run
    check: str  # a command that succeeds when the tool works
    note: str = ""  # one line for agents
    files: tuple[str, ...] = ()  # paths on the host, as written
    secrets: tuple[str, ...] = ()  # names, never values

    def data(self) -> dict:
        """As written in the project file, and as `-o json` prints it."""
        row = {"name": self.name, "install": list(self.install), "check": self.check}
        more = {"note": self.note, "files": list(self.files), "secrets": list(self.secrets)}
        return {**row, **{k: v for k, v in more.items() if v}}


def _text(value: Any, what: str, limit: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{what} must be a line of text")
    if any(ord(c) < 32 and c != "\t" or c in "\x7f\x85\u2028\u2029" for c in value):
        raise ValueError(f"{what} must be one line without control characters")
    if len(value) > limit:
        raise ValueError(f"{what} is longer than {limit} characters")
    return value.strip()


def _paths(raw: Any, where: str) -> tuple[str, ...]:
    if raw in (None, []):
        return ()
    if not isinstance(raw, list) or len(raw) > MAX_PATHS:
        raise ValueError(f"{where} files must be a list of at most {MAX_PATHS} paths on this machine")
    return tuple(_text(path, f"{where} files path {i}", MAX_LINE) for i, path in enumerate(raw, 1))


def _secrets(raw: Any, where: str) -> tuple[str, ...]:
    """The message never repeats what was written: it may be the value."""
    if raw in (None, []):
        return ()
    if not isinstance(raw, list) or len(raw) > MAX_SECRETS or not all(isinstance(n, str) and _SECRET.fullmatch(n) for n in raw):
        raise ValueError(f"{where} secrets must be a list of at most {MAX_SECRETS} names such as MY_TOKEN (capital letters, "
                         "digits and `_`); the values belong in koi's .env files")
    return tuple(dict.fromkeys(raw))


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
                       "" if note in (None, "") else _text(note, f"{where} note", MAX_NOTE),
                       _paths(raw.get("files"), where), _secrets(raw.get("secrets"), where))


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


def digest(tools: list[ProjectTool], files: dict[str, str] | None = None) -> str:
    """A stable hash of exactly what would run, in order; an approval holds only for it. Notes do not run. `files`:
    {tool name: hash of its files' contents}, for the tools that have some."""
    steps = [[t.name, list(t.install), t.check, *([{"files": (files or {})[t.name]}] if t.files else []),
              *([{"secrets": list(t.secrets)}] if t.secrets else [])] for t in tools]
    return hashlib.sha256(json.dumps(steps, ensure_ascii=True, separators=(",", ":")).encode()).hexdigest()


def approve(store, tools: list[ProjectTool], files: dict[str, str] | None = None) -> None:
    """Keep the person's yes in the project's store: the yaml, which kAI edits too, cannot say it for them."""
    store.set(APPROVED, digest(tools, files) if tools else None)


# ------------------------------------------------------------------ Dockerfile steps
def shown(line: str) -> str:
    """`line` with every invisible character written out: a person must see what they say yes to."""
    return "".join(c if c.isprintable() else c.encode("unicode_escape", "surrogatepass").decode() for c in line)


def _step(line: str, mounts: str = "") -> str:
    """One RUN for each line: joined with others, `a && b` could fail without stopping the build."""
    # Docker reads these itself instead of giving them to the shell: options, a JSON list, a here-document, a last
    # backslash (`parse` refuses that one; here it would pull the next line of the file into this RUN)
    if line.isascii() and line.isprintable() and not line.startswith(("-", "[")) and "<<" not in line \
            and not line.endswith("\\"):
        return f"RUN {mounts}{line}"
    return f"RUN {mounts}" + json.dumps(["/bin/sh", "-c", line]).replace("<", "\\u003c")


def _install(tool: ProjectTool, files: dict[str, str]) -> str:
    """Mounts, not COPY, ARG or ENV: what a line does not copy itself is not in the image."""
    mounts = f"--mount=type=bind,source=files/{files.get(tool.name, tool.name)},target={FILES_AT} " if tool.files else ""
    mounts += "".join(f"--mount=type=secret,id={name},required=true " for name in tool.secrets)
    return "\n".join(_step(line, mounts) for line in tool.install)


def _mounted(text: str, pattern: str) -> list[str]:
    found = [m[1] for options in _MOUNTS.findall(text) for option in options.split() if (m := re.fullmatch(pattern, option))]
    return list(dict.fromkeys(found))


def files_in(text: str) -> list[str]:
    """The hashes of the file copies a Dockerfile mounts."""
    return _mounted(text, rf"--mount=type=bind,source=files/([0-9a-f]{{64}}),target={FILES_AT}")


def secrets_in(text: str) -> list[str]:
    """The names of the secrets a Dockerfile asks koi for."""
    return _mounted(text, rf"--mount=type=secret,id=({_SECRET.pattern}),required=true")


def _label(tools: list[ProjectTool]) -> str:
    # In single quotes Docker changes nothing; the value itself has none
    value = json.dumps({t.name: t.check for t in tools}).replace("'", "\\u0027")
    return f"# koi reads this line: the command that checks each project tool after a build\nLABEL {CHECKS}='{value}'"


def steps(tools: list[ProjectTool], files: dict[str, str] | None = None) -> list[str]:
    """The blocks of the Dockerfile for `tools`. The checks come last: changing one installs nothing again. `files` as in
    `digest`; without it a tool's files are in `files/<tool name>/`, for a Dockerfile that is not koi's."""
    return [*(f"# project tool {t.name}\n{_install(t, files or {})}" for t in tools), _label(tools)] if tools else []


def checks_in(text: str) -> dict[str, str]:
    """{name: check} of a Dockerfile; ValueError when its owner broke the line."""
    found = re.findall(rf"^LABEL {re.escape(CHECKS)}=(.*)$", text, re.MULTILINE)
    if not found:
        return {}
    value = found[-1].strip()  # as Docker does: the last one counts
    try:
        checks = json.loads(value[1:-1]) if value[:1] == value[-1:] == "'" else None
    except ValueError:
        checks = None
    if not isinstance(checks, dict) or not all(isinstance(c, str) and c for c in checks.values()):
        raise ValueError(f"koi cannot read the line `LABEL {CHECKS}=` of the Dockerfile")
    return checks


def not_in(text: str, tools: list[ProjectTool], files: dict[str, str] | None = None) -> list[str]:
    """The blocks an edited Dockerfile lacks for `tools`; its owner adds them by hand."""
    try:
        checks = checks_in(text)
    except ValueError:
        checks = {}
    lacking = [t for t in tools if _install(t, files or {}) not in text]
    blocks = steps(lacking, files)[:-1]
    return [*blocks, _label(tools)] if blocks or any(checks.get(t.name) != t.check for t in tools) else []
