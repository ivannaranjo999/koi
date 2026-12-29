"""kAI's Claude Code settings: which koi commands run without a question, which files are never read.

koi owns only the rules it wrote (recorded in a file next to settings.json); the user's rules stay.
"""
from __future__ import annotations

import json
import re

from koi import paths
from koi.things.table import READ_VERBS

# Commands whose handlers change no setting, ticket or koi state, whatever arguments follow.
# The first ones are verbs of the table: its docstring has the rule that makes them safe.
# Left out on purpose: `doctor` (calls Claude for the usage check).
READ_COMMANDS = (*READ_VERBS, "status", "show release", "show summary", "logs", "todo ls", "todo show",
                 "workflow show", "role show", "config ls", "config get", "config path", "rule ls", "skill ls", "usage", "cost", "models")
MACHINE_COMMANDS = ("project ls",)  # no per-project form
EXACT_COMMANDS = ("digest", "todo", "-h")  # only as written: `digest --mark` writes state
_PROJECT_NAME = re.compile(r"[A-Za-z0-9._-]+")


def allow_rules(projects: list[str]) -> list[str]:
    """`koi CMD` rules, plus `koi -p NAME CMD` per project (no wildcard: it could cover a changing command)."""
    rules = [f"Bash(koi {c}:*)" for c in READ_COMMANDS + MACHINE_COMMANDS]
    rules += [f"Bash(koi {c})" for c in EXACT_COMMANDS]
    for name in projects:
        if _PROJECT_NAME.fullmatch(name):
            rules += [f"Bash(koi -p {name} {c}:*)" for c in READ_COMMANDS]
            rules.append(f"Bash(koi -p {name} digest)")
    return rules


def deny_rules() -> list[str]:
    """The .env files and their backups. `//` starts an absolute path in Claude Code's rules."""
    files = (paths.secrets_env(), paths.projects_config_dir() / "*.env", paths.config_backups_dir() / "*.env")
    return [f"Read(/{f})" for f in files]


def _object(text: str | None) -> dict | None:
    if text is None or not text.strip():
        return {}
    try:
        data = json.loads(text)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def merge(current: str | None, owned: str | None, projects: list[str]) -> tuple[str, str] | None:
    """(settings.json, record of koi's rules), or None when the current settings cannot be merged safely."""
    data = _object(current)
    perms = data.get("permissions", {}) if data is not None else None
    if not isinstance(perms, dict):
        return None
    before = _object(owned) or {}
    wanted = {"allow": allow_rules(projects), "deny": deny_rules()}
    for kind, rules in wanted.items():
        have = perms.get(kind, [])
        if not isinstance(have, list):
            return None
        old = before.get(kind) if isinstance(before.get(kind), list) else []
        keep = [r for r in have if r not in old and r not in rules]
        perms[kind] = rules + keep
    data["permissions"] = perms
    return json.dumps(data, indent=2) + "\n", json.dumps(wanted, indent=2) + "\n"
