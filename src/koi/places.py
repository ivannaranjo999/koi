"""The six places koi adapts to each project (plus how koi itself runs). Pure, no AI."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from koi.config import SECRET_NAMES

# id -> (title, one-line question); the order is the order `koi config ls` prints
PLACES: dict[str, tuple[str, str]] = {
    "commands": ("Commands", "how to check, run and deploy the project"),
    "gates": ("Gates", "where a human must say OK"),
    "rules": ("Rules", "what every change must follow"),
    "data": ("Data", "real data and secrets agents get or never get"),
    "knowledge": ("Knowledge", "what agents read first"),
    "tools": ("Tools", "MCP servers and skills per stage"),
    "koi": ("How koi runs", "billing, limits, models, runner, git branches, notifications"),
}

# shown when a place has no rows, so every place always appears
EMPTY_NOTE = {
    "rules": "house rules, no settings (koi rule ls; add one: koi rule add NAME TEXT)",
    "gates": "none shown (project settings: pass -p NAME)",
}

_KEYS = {"git.auto_merge": "gates", "git.release": "gates",  # a human OK before merge or release
         "runner.mounts": "data", "runner.mount_copy_max_mb": "data", "runner.mounts_rw": "data"}  # what agents get
_GROUPS = {"data": "data", "brain": "knowledge", "knowledge": "knowledge", "mcp": "tools", "skills": "tools"}


def heading(place: str) -> str:
    title, question = PLACES[place]
    return f"{title}: {question}"


def gate_lines(workflow) -> list[str]:
    """One line per approve stage of a workflow: which tickets it asks about, and what follows the OK."""
    about = {"design": "design work (uiux tickets and tickets with screenshots)"}
    return [f"{s.id}: asks for your OK about {about.get(s.when, 'every ticket')}, then {s.on_pass}"
            for s in workflow.stages if s.kind == "approve"]


def place_of(key: str, group: str) -> str:
    """The place a setting belongs to."""
    if key in _KEYS:
        return _KEYS[key]
    if key.startswith("commands."):
        return "commands"
    if key in SECRET_NAMES:
        return "data"
    return _GROUPS.get(group, "koi")


def effective_check_command(check: str | None, verify: str | None, ci_found: Callable[[], bool]) -> str:
    """The full-check command: "" = auto (`koi ci-check` when CI is found, else verify); "off" = none."""
    cmd = (check or "").strip()
    if not cmd:
        try:
            found = ci_found()
        except Exception:  # noqa: BLE001
            found = False
        cmd = "koi ci-check" if found else (verify or "").strip()
    return "" if cmd.lower() == "off" else cmd


def detected(repo: Path | None, key: str, value: Any, origin: str, verify: str = "") -> tuple[Any, str]:
    """(value, origin), with origin "detected" when koi works the value out itself. Later stages add keys."""
    if key != "commands.check" or origin != "built-in default" or repo is None or not Path(repo).is_dir():
        return value, origin

    def ci_found() -> bool:
        from koi.ci import detect_ci

        return detect_ci(Path(repo)).found

    command = effective_check_command(value, verify, ci_found)
    return (command, "detected") if command else (value, origin)
