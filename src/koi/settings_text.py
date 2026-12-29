"""Settings as text for people: one value (`koi get config KEY`), the table of docs/settings.md and the help of
`koi set config -h`. Reads no files."""

from __future__ import annotations

import json
import textwrap
from typing import Any

from koi import yamledit
from koi.settings_registry import REGISTRY, all_settings
from koi.settings_schema import GROUPS, Setting
from koi.settings_values import machine_wide_ok


def show(value: Any) -> str:
    """A value as YAML text (what `koi get config KEY` prints)."""
    if value is None:
        return "null"
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False)
    try:
        return yamledit.format_scalar(value)
    except ValueError:
        return str(value)


def _allowed(s: Setting) -> str:
    if s.secret:
        return "secret"
    if s.choices:
        return " \\| ".join(map(str, s.choices))
    parts = []
    if s.min is not None and s.max is not None:
        parts.append(f"{s.min}–{s.max}")
    elif s.min is not None:
        parts.append(f"≥ {s.min}")
    elif s.max is not None:
        parts.append(f"≤ {s.max}")
    if s.nullable:
        parts.append("or null")
    return " ".join(parts)


def _default_cell(s: Setting) -> str:
    if s.secret:
        return "—"
    if s.key == "project.repo":
        return "(required)"
    return f"`{show(s.default)}`"


def _where(s: Setting) -> str:
    if s.secret:
        return "project .env, shared .env" if s.scope == "secret_shared" else "project .env"
    if s.scope == "global":
        return "machine-wide"
    return "project and machine-wide" if machine_wide_ok(s) else "project"


def markdown() -> str:
    """The settings table for docs/settings.md (key | type | default | allowed | restart | help)."""
    lines = [
        "| key | type | default | allowed | restart | set in | help |",
        "|---|---|---|---|---|---|---|",
    ]
    families: dict[str, list[Setting]] = {}
    for s in REGISTRY.values():
        if s.family:
            families.setdefault(s.family, []).append(s)
    seen: set[str] = set()
    for s in REGISTRY.values():
        key, default, help_ = s.key, _default_cell(s), s.help
        if s.family:
            if s.family in seen:
                continue
            seen.add(s.family)
            members = families[s.family]
            key = s.family
            defaults = {show(m.default) for m in members}
            if len(defaults) == 1:
                default = f"`{defaults.pop()}`"
            elif s.family.startswith("roles."):
                default = ", ".join(f"{m.key.split('.')[1]} `{show(m.default)}`" for m in members)
            else:
                default = "per role (`koi get config -a`)"
        typ = "secret" if s.secret else s.type
        restart = "yes" if s.restart else "no"
        lines.append(f"| `{key}` | {typ} | {default} | {_allowed(s)} | {restart} | {_where(s)} | {help_} |")
    return "\n".join(lines) + "\n"


def epilog() -> str:
    """The settings per group, for `koi set config -h`."""
    out = ["settings by group (koi get config --group G shows values):"]
    for group, about in GROUPS.items():
        keys = []
        for s in all_settings(group):
            k = s.family or s.key
            if k not in keys:
                keys.append(k)
        if keys:
            out.append(f"  {group}: {about}")
            out.append(textwrap.fill(", ".join(keys), 100, initial_indent="    ", subsequent_indent="    "))
    return "\n".join(out)
