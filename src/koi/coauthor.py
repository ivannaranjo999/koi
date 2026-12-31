"""Who asked for a ticket, who authors its commits, and the `Co-authored-by` lines that give credit. Pure helpers, stdlib only."""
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


def is_off(setting: object) -> bool:
    """`git.co_author: off`. YAML 1.1 reads an unquoted `off` as False."""
    return setting is False or isinstance(setting, str) and setting.strip().lower() == OFF


def valid_setting(value: str) -> bool:
    return is_off(value) or parse(value) is not None


# --- commit identity: who authors commits and who is credited -------------------------------------------------
KOI_IDENTITY = f"koi <{KOI_EMAIL}>"  # the only koi identity; no other email is ever invented


def project_human(repo: Path | str, setting: str | None = None) -> str | None:
    """The project's human: `git.co_author` when it is a valid "Name <email>", else the repo's git user, else None."""
    if isinstance(setting, str) and (p := parse(setting)) and p[1].lower() != KOI_EMAIL:
        return f"{p[0]} <{p[1]}>"
    local = local_identity(repo)
    if local and (p := parse(local)) and p[1].lower() == KOI_EMAIL:
        return None
    return local


def resolve_human(requested_by: object, repo: Path | str, setting: str | None = None) -> str | None:
    """The ticket's requester (unless it is koi's own email), else `project_human`."""
    p = parse(requested_by)
    if p and p[1].lower() != KOI_EMAIL:
        return f"{p[0]} <{p[1]}>"
    return project_human(repo, setting)


def commit_identity(humans, repo: Path | str, setting: str | None = None) -> tuple[str | None, list[str]]:
    """(author "Name <email>" or None, trailer lines) for commits.

    `humans`: requested_by strings (or objects with `requested_by`). The first one authors; koi and the other humans are
    co-authors. No human resolvable, or `git.co_author: off`: koi authors (None) and nobody is credited."""
    if is_off(setting):
        return None, []
    resolved: list[str] = []
    seen: set[str] = set()
    for h in humans:
        who = resolve_human(getattr(h, "requested_by", h), repo, setting)
        if who and (key := parse(who)[1].lower()) not in seen:
            seen.add(key)
            resolved.append(who)
    if not resolved and (who := project_human(repo, setting)):
        resolved.append(who)
    if not resolved:
        return None, []
    return resolved[0], [f"Co-authored-by: {KOI_IDENTITY}"] + [f"Co-authored-by: {w}" for w in resolved[1:]]
