"""Read Claude subscription usage with `claude -p "/usage"`.

`/usage` is a local command: it costs no tokens. Its text is not a documented API, so the
parser is strict and returns None for anything it does not understand; callers must then
fall back to cautious behaviour.

Example text (Claude Code 2.1.339):
    You are currently using your subscription to power your Claude Code usage

    Current session: 63% used · resets Dec 8, 3:10pm (Europe/Madrid)
    Current week (all models): 75% used · resets Dec 8, 7pm (Europe/Madrid)
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_LINE = re.compile(
    r"^\s*Current (?P<kind>session|week)[^:\n]*:\s*(?P<pct>\d+(?:\.\d+)?)\s*%\s*used"
    r"(?:\s*[·\-|,]\s*resets\s+(?P<reset>[^\n]+))?",
    re.I | re.M,
)
_RESET = re.compile(
    r"^(?:(?P<mon>[A-Za-z]{3})[a-z]*\.?\s+(?P<day>\d{1,2}),?\s+)?(?:at\s+)?"
    r"(?P<h>\d{1,2})(?::(?P<m>\d{2}))?\s*(?P<ampm>am|pm)?\s*(?:\((?P<tz>[^)]+)\))?\s*$",
    re.I,
)
_MONTHS = {m: i for i, m in enumerate(("jan feb mar apr may jun jul aug sep oct nov dec").split(), 1)}


@dataclass
class Window:
    pct: float
    resets: dt.datetime | None


@dataclass
class Usage:
    session: Window | None = None
    weeks: list[Window] = field(default_factory=list)  # "all models" plus any per-model weekly lines
    subscription: bool = False
    raw: str = ""

    @property
    def windows(self) -> list[Window]:
        return ([self.session] if self.session else []) + self.weeks

    @property
    def peak(self) -> float:
        return max((w.pct for w in self.windows), default=0.0)

    def summary(self) -> str:
        parts = []
        if self.session:
            parts.append(f"session {self.session.pct:.0f}%{_fmt_reset(self.session.resets)}")
        for w in self.weeks:
            parts.append(f"week {w.pct:.0f}%{_fmt_reset(w.resets)}")
        return ", ".join(parts) or "no limits reported"


def _fmt_reset(when: dt.datetime | None) -> str:
    return f" (resets {when.astimezone().strftime('%a %H:%M')})" if when else ""


def parse_reset(text: str, now: dt.datetime) -> dt.datetime | None:
    m = _RESET.match(text.strip())
    if not m:
        return None
    tz = now.tzinfo
    if m.group("tz"):
        try:
            tz = ZoneInfo(m.group("tz").strip())
        except (ZoneInfoNotFoundError, ValueError):
            return None
    local_now = now.astimezone(tz)
    hour, minute = int(m.group("h")), int(m.group("m") or 0)
    ampm = (m.group("ampm") or "").lower()
    if ampm == "pm" and hour != 12:
        hour += 12
    elif ampm == "am" and hour == 12:
        hour = 0
    if hour > 23 or minute > 59:
        return None
    if m.group("mon"):
        month = _MONTHS.get(m.group("mon").lower()[:3])
        if not month:
            return None
        when = local_now.replace(month=month, day=int(m.group("day")), hour=hour, minute=minute, second=0, microsecond=0)
        if when < local_now - dt.timedelta(days=1):  # "Jan 2" seen in late December
            when = when.replace(year=when.year + 1)
    else:
        when = local_now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if when < local_now:
            when += dt.timedelta(days=1)
    return when


def parse(text: str, now: dt.datetime | None = None) -> Usage | None:
    now = now or dt.datetime.now().astimezone()
    usage = Usage(subscription="subscription" in text.lower(), raw=text)
    for m in _LINE.finditer(text):
        reset = parse_reset(m.group("reset"), now) if m.group("reset") else None
        window = Window(float(m.group("pct")), reset)
        if m.group("kind").lower() == "session":
            usage.session = window
        else:
            usage.weeks.append(window)
    return usage if usage.windows else None


# With either of these set, `/usage` reports the session's cost instead of the plan's limits
# (seen with CLAUDE_CODE_OAUTH_TOKEN on Claude Code 2.1.339), so read usage with the normal login.
_CREDENTIAL_VARS = ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")


def usage_env(environ: dict[str, str] | None = None) -> dict[str, str]:
    return {k: v for k, v in (environ if environ is not None else os.environ).items() if k not in _CREDENTIAL_VARS}


def fetch(claude_bin: str = "claude", timeout: int = 60) -> Usage | None:
    """Run `/usage` headless with the machine's normal Claude login.

    Returns None if the CLI fails or the output is not understood.
    """
    try:
        with tempfile.TemporaryDirectory(prefix="koi-usage-") as tmp:
            proc = subprocess.run(
                [claude_bin, "-p", "/usage", "--output-format", "json", "--no-session-persistence"],
                capture_output=True,
                text=True,
                timeout=timeout,
                cwd=tmp,
                env=usage_env(),
            )
        data = json.loads(proc.stdout)
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        return None
    if data.get("is_error"):
        return None
    return parse(str(data.get("result", "")))
