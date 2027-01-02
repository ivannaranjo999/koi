"""Settings as text for people: one value (`koi get config KEY`), and the help of `koi set config -h`. Reads no files."""

from __future__ import annotations

import json
import textwrap
from typing import Any

from koi import machine_billing, yamledit
from koi.settings_registry import all_settings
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


def _where(s: Setting) -> str:
    if s.secret:
        return "project .env, shared .env" if s.scope == "secret_shared" else "project .env"
    if s.scope == "global" or s.key in machine_billing.KEYS:
        return "machine-wide"
    return "project and machine-wide" if machine_wide_ok(s) else "project"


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
