"""`koi get jobs` as short rows (docs/glance.md): name, state word, last and next; the long text is in `koi describe job NAME`."""
from __future__ import annotations

import datetime as dt

from koi import deploy_jobs, glance, jobs, textfmt
from koi.views.notes import WIDE

_STATES = {"ok": ("ok", "ok"), "off": ("waits", "off"), "failing": ("failed", "failed"),
           "never ran": ("waits", "never ran"), "overdue": ("you", "overdue")}  # chip -> (symbol, word)
_FACT_WORDS = 7


def _span(seconds: float) -> str:
    if seconds < 60:
        return f"{int(seconds)}s"
    if seconds < 3600:
        return f"{int(seconds / 60)}m"
    if seconds < 48 * 3600:
        return f"{int(seconds / 3600)}h"
    return f"{int(seconds / 86400)}d"


def _away(iso, now: dt.datetime) -> float | None:
    """Seconds from `now` to the time (negative = past); None when unknown."""
    try:
        t = dt.datetime.fromisoformat(str(iso))
    except ValueError:
        return None
    return (t.replace(tzinfo=t.tzinfo or dt.timezone.utc) - now).total_seconds()


def _last(r: dict, now: dt.datetime) -> str:
    away = _away(r["last_run"], now)
    return "never" if away is None else f"{_span(max(0, -away))} ago"


def _next(r: dict, now: dt.datetime) -> str:
    if not r["enabled"]:
        return "-"
    if r["running"]:
        return "running"
    if r["schedule"] == deploy_jobs._SCHEDULE["manual"]:
        return "by hand"
    if r["schedule"] == jobs.AFTER_YES:
        return "after a yes"
    away = _away(r["next_run"], now)
    return "-" if away is None else "due" if away <= 0 else f"in {_span(away)}"


def _what(r: dict) -> str:
    """The start of the error of a failed job, else what the job is."""
    if r["last_ok"] is not False:
        return textfmt.plain(r["title"])
    words = textfmt.plain(str(r.get("last_error") or r.get("last_result") or r["title"])).split()
    return " ".join(words[:_FACT_WORDS]) + (" ..." if len(words) > _FACT_WORDS else "")


def render(rows: list[dict], now: dt.datetime | None = None) -> str:
    """`rows` of `routines.overview`."""
    now = now or dt.datetime.now(dt.timezone.utc)
    unicode, wide = textfmt.symbols(), textfmt.width() >= WIDE
    body = []
    for r in rows:
        symbol, word = ("now", "running") if r["running"] else _STATES.get(r["chip"], ("waits", r["chip"]))
        row = (r["name"], f"{glance.symbol(symbol, unicode)} {word}", _last(r, now), _next(r, now))
        if wide:
            took = r.get("duration_s")
            row += ("-" if took is None else _span(float(took)), _what(r))
        body.append(row)
    heads = ["JOB", "NOW", "LAST", "NEXT", *(["TOOK", "WHAT"] if wide else [])]
    return textfmt.table(heads, body, flex=5 if wide else None, right=[4] if wide else [])
