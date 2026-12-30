"""The six places koi adapts to each project (plus how koi itself runs). Pure, no AI."""
from __future__ import annotations

from koi.config_secrets import SECRET_NAMES

# id -> (title, one-line question); the order is the order `koi get config` prints
PLACES: dict[str, tuple[str, str]] = {
    "commands": ("Commands", "how to test, run and deploy the project"),
    "gates": ("Gates", "where a human must say OK"),
    "rules": ("Rules", "what every change must follow"),
    "data": ("Data", "real data and secrets agents get or never get"),
    "knowledge": ("Knowledge", "what agents read first"),
    "tools": ("Tools", "MCP servers and skills per stage"),
    "koi": ("How koi runs", "billing, limits, models, runner, git branches, notifications"),
}

# shown when a place has no rows, so every place always appears
EMPTY_NOTE = {
    "rules": "house rules, no settings (koi get rules; add one: koi create rule NAME TEXT)",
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
    return [f"{s.id}: asks for your OK about {s.asks_about}, then {s.on_pass}"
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
