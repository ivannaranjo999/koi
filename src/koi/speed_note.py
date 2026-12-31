"""The sentences above the usage table (the Speed box's "why", `koi describe usage`). Pure.

The table says which window holds koi back and until when, so a sentence only says what the table cannot."""

from __future__ import annotations

import datetime as dt

from koi import reason

USAGE = ("week_pace", "session_pace", "usage_line", "usage_slow", "usage_gate")  # causes a window row can show
SAME_END = dt.timedelta(minutes=2)  # a window's time and the pause end this close are the same end
NO_WINDOWS = "No usage window details yet (API billing, or koi has not read /usage)."


def _at(iso) -> dt.datetime | None:
    try:
        return dt.datetime.fromisoformat(str(iso))
    except ValueError:
        return None


def explained(cause: str, windows: list, pause: dict | None) -> bool:
    """A row of the table says what holds or slows koi. For a usage pause it must also name the end koi follows:
    a pause after a refused run can outlast what `/usage` shows."""
    if not pause:
        return cause in USAGE and any(w.get("state") in ("slow", "stop") for w in windows)
    if pause.get("by") == "you":
        return False
    until = _at(pause.get("until"))
    ends = [at for w in windows if w.get("state") == "stop" and (at := _at(w.get("again")))]
    return bool(until and ends) and abs(max(ends) - until) <= SAME_END


def note(cause: str, text: str, windows: list, pause: dict | None, main: dict | None, same_file: int) -> list[str]:
    """At most the cause `text` and one second cause the table cannot show (`main`: the limit of
    `limit_reasons.summary`, `same_file`: tickets that wait for files in use)."""
    if cause == "full":
        return [] if windows else [NO_WINDOWS]
    out = [] if explained(cause, windows, pause) else [text]
    if main and main["code"] != cause and main["code"] not in USAGE:
        out.append(reason.limit(main))
    elif not main and same_file and cause != "same_file_cap":
        out.append(reason.short("same_file_cap", same_file=same_file))
    return out
