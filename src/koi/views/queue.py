"""`koi ls --queue` as short words (docs/glance.md): one header with the global reason, then RUNNING, MERGING, NEXT
and one row per wait word. Reads the saved queue snapshot, also one of an older koi."""
from __future__ import annotations

import re
from typing import Any

from koi import activities, glance, queue, textfmt, times
from koi.views.notes import WIDE

_CAUSES = (("week usage ahead of pace", "week_pace"), ("session usage ahead of pace", "session_pace"),
           ("week pacing", "week_pace"), ("session pacing", "session_pace"),
           ("usage near", "usage_line"), ("usage over", "usage_line"), ("cannot read your", "unknown_usage"),
           ("api budget", "api_cap"), ("paused by you", "by you"))
_IN_LINE = ("merge_check", "merge_lane", "check_running", "check_slot", "check_waiting")  # MERGING says these
_RUNNING_STAGES = ("landing", "merging", "checking", "merge_check")
_g = queue._g


def _cause(limit: dict) -> str:
    """The short cause of the global limit; the snapshot keeps it only inside the headline."""
    text = f"{_g(limit, 'text', '')} {_g(limit, 'detail', '')}".lower()
    for part, cause in _CAUSES:
        if part in text:
            return cause if " " in cause else glance.cause_word(cause)
    return glance.word(str(_g(limit, "code")), limit)


def _header(now: dict, unicode: bool) -> str:
    used, mx = _g(now, "agents_used", 0), _g(now, "agents_max")
    parts = [f"agents {glance.slots(used, mx, unicode) if mx is not None else used}"]
    if others := activities.work_text(_g(now, "work")):
        parts.append(others)
    changes = str(_g(now, "changes_at") or "")
    if changes[:1].isdigit():
        changes = f"until {textfmt.when(changes)}"
    if limit := _g(now, "limit"):
        code = str(_g(limit, "code") or "")
        group = queue.info(code).group
        state = "paused" if group == "pause" or code in ("usage_gate", "docker_gate") else \
            "slow" if code in ("usage_slow", "tool_gate") else "waits"
        if code:
            cause = _cause(limit)
            why = state if cause == state else f"{state}: {cause}"
        else:  # a snapshot without a code: its own sentence
            why = str(_g(limit, "text") or "a limit")
        resume = re.search(r"Resuming (.+?)\.?$", str(_g(limit, "text") or ""))
        end = f"until {resume[1]}" if resume and code else changes
        parts.append(f"{why}, {end}" if end else why)
    elif changes:
        parts.append(changes)
    return times.localize("  ".join(parts))


def _block(label: str, items: list[str], sep: str, pad: int) -> str:
    """`LABEL   item item`, wrapped between items only, continuation lines under the first item."""
    lines, line = [], label.ljust(pad)
    for item in items:
        if len(line) > pad and len(line) + len(sep) + len(item) > textfmt.width():
            lines.append(line.rstrip())
            line = " " * pad
        line += (sep if len(line) > pad else "") + item
    return "\n".join(lines + [line.rstrip()])


def _running(rows: list, wide: bool) -> str:
    body = [("RUNNING" if i == 0 else "", _g(r, "id"), _g(r, "role") or "-", _g(r, "model") or "no AI",
             activities.elapsed(_g(r, "since"), None), *([textfmt.plain(str(_g(r, "title") or ""))] if wide else []))
            for i, r in enumerate(rows)]
    heads = ["", "ID", "ROLE", "MODEL", "FOR", *(["TITLE"] if wide else [])]
    out = textfmt.table(heads, body, flex=5 if wide else None, right=[4])
    return out if wide else out.split("\n", 1)[1]


def _merging(line: list, unicode: bool, pad: int) -> str:
    """The merge queue in one block: what runs now (and the first in line) with its word, then the order."""
    said, rest = [], []
    for i, e in enumerate(line):
        stage = str(_g(e, "stage") or "")
        word = _g(e, "short") or glance.line_word(stage, _g(e, "blocked_by"))
        if stage in _RUNNING_STAGES or i == 0:
            symbol = glance.symbol("now" if stage in _RUNNING_STAGES else "waits", unicode)
            said.append(f"{_g(e, 'id')} {symbol} {word},")
        else:
            rest.append(str(_g(e, "id")))
    if rest:
        rest[0] = f"then {rest[0]}"
    else:
        said[-1] = said[-1].rstrip(",")
    return _block("MERGING", said + rest, " ", pad)


def _word(code: str, reason: dict) -> str:
    if code in queue.CODES or code.startswith("status:"):
        return glance.word(code, reason)
    return textfmt.plain(str(_g(reason, "text") or code))  # a code this koi does not know


def _waiting(snap: dict, in_line: set, wide: bool) -> str:
    limit = str(_g(_g(_g(snap, "now"), "limit"), "code") or "")
    rows: dict[str, dict[str, Any]] = {}
    for grp in _g(snap, "waiting", []) or []:
        code = str(_g(grp, "code", ""))
        for e in _g(grp, "entries", []) or []:
            tid = str(_g(e, "id"))
            if code in _IN_LINE and tid in in_line:
                continue
            reason = next((r for r in _g(e, "reasons", []) or [] if _g(r, "code") == code), {})
            word = _word(code, reason)
            if code == limit and queue.info(code).group in ("pause", "gate"):
                word = "held"  # the header says why
            row = rows.setdefault(word, {"ids": [], "when": {}})
            row["ids"].append(tid)
            if clears := _g(reason, "clears_when"):
                row["when"][textfmt.plain(str(clears))] = None
    if not rows:
        return ""
    body = [(word, len(r["ids"]), " ".join(r["ids"]), *([" / ".join(r["when"]) or "-"] if wide else []))
            for word, r in sorted(rows.items(), key=lambda kv: -len(kv[1]["ids"]))]
    heads = ["WAITS FOR", "N", "TICKETS", *(["STARTS WHEN"] if wide else [])]
    return textfmt.table(heads, body, wrap=[2, 3] if wide else [2], right=[1])


def render_text(snap: dict[str, Any]) -> str:
    unicode, wide = textfmt.symbols(), textfmt.width() >= WIDE
    pad = 9  # the width of the label column of the RUNNING table
    out = [_header(_g(snap, "now", {}) or {}, unicode)]
    body = []
    if run := _g(snap, "running", []) or []:
        body.append(_running(run, wide))
    line = _g(snap, "merge_queue") or []
    if line:
        body.append(_merging(line, unicode, pad))
    if nxt := _g(snap, "next", []) or []:
        body.append(_block("NEXT", [f"{_g(e, 'rank', '-')} {_g(e, 'id')}" for e in nxt], "   ", pad))
    if body:
        out.append("\n".join(body))
    if waiting := _waiting(snap, {str(_g(e, "id")) for e in line}, wide):
        out.append(waiting)
    return "\n\n".join(out)
