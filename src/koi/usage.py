"""Read Claude subscription usage with `claude -p "/usage"`.

`/usage` is a local command: it costs no tokens. Its text is not a documented API, so the
parser is strict and returns None for anything it does not understand; callers must then
fall back to cautious behaviour.

Example text (Claude Code 2.1.339):
    You are currently using your subscription to power your Claude Code usage

    Current session: 63% used · resets Dec 8, 3:10pm (Europe/Madrid)
    Current week (all models): 75% used · resets Dec 8, 7pm (Europe/Madrid)

Newer versions put extra `·` segments between the percentage and the reset time:
    Current session: 72% used · 4h 23m of 5h · resets Dec 11, 6:40pm (Europe/Madrid)
    Current week (all models): 73% used · day 3 of 7 · resets Dec 15, 7pm (Europe/Madrid)
The `resets` segment may sit anywhere after `% used`; unknown segments are ignored.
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
    r"(?P<rest>[^\n]*)",
    re.I | re.M,
)
_RESET = re.compile(
    r"^(?:(?P<mon>[A-Za-z]{3})[a-z]*\.?\s+(?P<day>\d{1,2}),?\s+)?(?:at\s+)?"
    r"(?P<h>\d{1,2})(?::(?P<m>\d{2}))?\s*(?P<ampm>am|pm)?\s*(?:\((?P<tz>[^)]+)\))?\s*$",
    re.I,
)
_MONTHS = {m: i for i, m in enumerate(("jan feb mar apr may jun jul aug sep oct nov dec").split(), 1)}

from koi import times


@dataclass
class Window:
    pct: float
    resets: dt.datetime | None
    span_s: float | None = None  # window length in seconds ("of 5h"); informational
    span_part_s: float | None = None  # first duration of "4h 23m of 5h", in seconds
    day: tuple[int, int] | None = None  # ("day 3 of 7") -> (3, 7)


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

    def summary(self, raw: bool = False) -> str:
        """`raw=True`: reset times as UTC tokens (stored or dashboard text), else local."""
        parts = []
        if self.session:
            parts.append(f"session {self.session.pct:.0f}%{_fmt_reset(self.session.resets)}")
        for w in self.weeks:
            parts.append(f"week {w.pct:.0f}%{_fmt_reset(w.resets)}")
        text = ", ".join(parts) or "no limits reported"
        return text if raw else times.localize(text)


def _fmt_reset(when: dt.datetime | None) -> str:
    return f" (resets {times.token(when)})" if when else " (reset time unknown)"


def any_reset_unknown(u: "Usage") -> bool:
    """True when some window has a percentage but no reset time (shown as "reset time unknown")."""
    return any(w.resets is None for w in u.windows)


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


_SEG_SPLIT = re.compile(r"\s*[·|]\s*")
_DURATION = re.compile(r"(\d+(?:\.\d+)?)\s*([dhm])\b", re.I)
_SPAN = re.compile(r"^(?P<a>(?:\d+(?:\.\d+)?\s*[dhm]\s*)+)of\s+(?P<b>(?:\d+(?:\.\d+)?\s*[dhm]\s*)+)$", re.I)
_DAY = re.compile(r"^day\s+(\d+)\s+of\s+(\d+)$", re.I)


def _seconds(text: str) -> float:
    return sum(float(n) * {"d": 86400, "h": 3600, "m": 60}[u.lower()] for n, u in _DURATION.findall(text))


def _window(pct: float, rest: str, now: dt.datetime) -> Window:
    w = Window(pct, None)
    for seg in _SEG_SPLIT.split(rest.strip().lstrip(",-").strip()):
        seg = seg.strip().lstrip(",-").strip()
        if not seg:
            continue
        if re.match(r"resets\b", seg, re.I):
            if w.resets is None:
                w.resets = parse_reset(seg[6:], now)
        elif m := _SPAN.match(seg):
            w.span_part_s, w.span_s = _seconds(m.group("a")), _seconds(m.group("b"))
        elif m := _DAY.match(seg):
            w.day = (int(m.group(1)), int(m.group(2)))
    return w


def parse(text: str, now: dt.datetime | None = None) -> Usage | None:
    now = now or dt.datetime.now().astimezone()
    usage = Usage(subscription="subscription" in text.lower(), raw=text)
    for m in _LINE.finditer(text):
        window = _window(float(m.group("pct")), m.group("rest"), now)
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


def fetch_raw(claude_bin: str = "claude", timeout: int = 60) -> str | None:
    """Run `/usage` headless with the machine's normal Claude login; return its text.

    Returns None if the CLI fails.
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
    return str(data.get("result", ""))


def fetch(claude_bin: str = "claude", timeout: int = 60) -> Usage | None:
    """`fetch_raw` + `parse`. Returns None if the CLI fails or the output is not understood."""
    text = fetch_raw(claude_bin, timeout)
    return None if text is None else parse(text)
