"""Times inside sentences: a UTC token the browser can show in the viewer's timezone.

A token is an ISO timestamp with minute precision and an explicit offset, `2026-12-22T20:23+00:00`.
It has no seconds on purpose, so ordinary ISO strings in logs, tickets and messages are never touched.
The same pattern is in `web/static/js/core.js` (`TIME_TOKEN`). Pure, stdlib only.
"""

from __future__ import annotations

import datetime as dt
import os
import re
from pathlib import Path
from zoneinfo import ZoneInfo

TOKEN_RE = re.compile(r"(?<!\w)\d{4}-\d\d-\d\dT\d\d:\d\d\+00:00(?!\w)", re.ASCII)


def _parse(value: str | dt.datetime | None) -> dt.datetime | None:
    """An aware datetime from an ISO string or datetime (naive counts as UTC), else None."""
    if not value:
        return None
    try:
        d = value if isinstance(value, dt.datetime) else dt.datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)


def token(value: str | dt.datetime | None) -> str:
    """The time token for a sentence, "" when missing or unreadable."""
    d = _parse(value)
    return d.astimezone(dt.timezone.utc).isoformat(timespec="minutes") if d else ""


def local(value: str | dt.datetime | None) -> str:
    """`Tue 21:23` in this process's timezone, "" when unreadable."""
    d = _parse(value)
    return d.astimezone().strftime("%a %H:%M") if d else ""


def clock(value: str | dt.datetime | None, now: dt.datetime | None = None) -> str:
    """The shortest local form of a coming time: `21:23` within a day, else `Tue 21:23`; "?" when unreadable."""
    d = _parse(value)
    if d is None:
        return "?"
    near = d - (now or dt.datetime.now(dt.timezone.utc)) < dt.timedelta(days=1)
    return d.astimezone().strftime("%H:%M") if near else local(d)


def localize(text: str) -> str:
    """Replace every token in `text` with its local form; anything else stays as it is."""
    return TOKEN_RE.sub(lambda m: local(m.group()) or m.group(), text)


def short(text: str, now: dt.datetime | None = None) -> str:
    """Like `localize`, naming the day only when it is not today: `11:48`, `Wed 11:48`, `08 Jan 11:48`."""
    now = (now or dt.datetime.now(dt.timezone.utc)).astimezone()

    def form(m) -> str:
        d = _parse(m.group())
        if not d:
            return m.group()
        d = d.astimezone()
        days = (d.date() - now.date()).days
        return d.strftime("%H:%M" if days == 0 else "%a %H:%M" if abs(days) <= 6 else "%d %b %H:%M")

    return TOKEN_RE.sub(form, text)


def _loadable(name: str) -> str | None:
    try:
        ZoneInfo(name)
    except Exception:  # unknown, malformed or a directory: try the next source
        return None
    return name


def host_tz(localtime: str | Path = "/etc/localtime", timezone: str | Path = "/etc/timezone") -> str | None:
    """The host's IANA timezone name from `$TZ`, the localtime link or `/etc/timezone`; None if unknown."""
    env = os.environ.get("TZ", "").removeprefix(":")
    if env and not env.startswith("/") and _loadable(env):
        return env
    _, found, name = os.path.realpath(localtime).rpartition("zoneinfo/")
    if found and _loadable(name):
        return name
    try:
        name = Path(timezone).read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return None
    return _loadable(name) if name else None
