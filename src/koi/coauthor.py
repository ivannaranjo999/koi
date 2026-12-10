"""Who asked for a ticket, and the `Co-authored-by` trailer that gives them credit. Pure helpers, stdlib only."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

KOI_EMAIL = "koi@localhost"
OFF = "off"
_RE = re.compile(r"^([^<>\r\n]+?)\s*<([^<>\s\r\n]+@[^<>\s\r\n]+)>$")


def _git_config(repo: Path | str, key: str) -> str | None:
    try:
        p = subprocess.run(["git", "config", key], cwd=repo, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    out = p.stdout.strip()
    return out if p.returncode == 0 and out else None


def local_identity(repo: Path | str) -> str | None:
    """`Name <email>` from git's user.name / user.email in the repo; None if either is missing (never invented)."""
    name, email = _git_config(repo, "user.name"), _git_config(repo, "user.email")
    if not name or not email:
        return None
    ident = f"{name} <{email}>"
    return ident if parse(ident) else None


def parse(s: object) -> tuple[str, str] | None:
    """Split `Name <email>`; None when malformed (newlines, several <..>, no @ in the email)."""
    if not isinstance(s, str):
        return None
    m = _RE.match(s.strip())
    return (m.group(1).strip(), m.group(2)) if m else None


def valid_setting(value: str) -> bool:
    return value.strip().lower() == OFF or parse(value) is not None


def trailer(requested_by: object, setting: str | None = None) -> str | None:
    """The `Co-authored-by: Name <email>` line, or None (setting `off`, nothing valid, or koi's own identity)."""
    if isinstance(setting, str) and setting.strip():
        if setting.strip().lower() == OFF:
            return None
        who = parse(setting) or parse(requested_by)  # an invalid override falls back to the ticket's value
    else:
        who = parse(requested_by)
    if who is None or who[1].lower() == KOI_EMAIL:
        return None
    return f"Co-authored-by: {who[0]} <{who[1]}>"


def trailers_for(tickets, setting: str | None = None) -> list[str]:
    """Trailers for tickets (objects with `requested_by`, or plain strings), one per email, first appearance first."""
    out: list[str] = []
    seen: set[str] = set()
    for t in tickets:
        t_line = trailer(getattr(t, "requested_by", t), setting)
        if t_line is None:
            continue
        key = t_line.rsplit("<", 1)[1].lower()
        if key not in seen:
            seen.add(key)
            out.append(t_line)
    return out
