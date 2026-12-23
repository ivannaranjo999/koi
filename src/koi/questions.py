"""Planner questions, the planner's self-interview and its assumptions (T-406). Pure: no I/O, no AI.

A ticket keeps its questions in the front-matter key `questions`, a list of dicts:
    id (Q1..), text, default, kind (go: work starts on the default; wait: work waits for an answer), yes_no,
    status (open | answered), answer, answered_at, asked, differs (answer is not the default), handled, role
The engine, CLI and dashboard share these rules; board writes are in `koi.answers`.
"""

from __future__ import annotations

import re
from typing import Any

MAX_QUESTIONS = 3
MAX_INTERVIEW = 8
MODES = ("auto", "never_wait", "always_wait")  # setting `planner.questions`
KINDS = ("go", "wait")
_FORCED_KIND = {"never_wait": "go", "always_wait": "wait"}
_LOG = re.compile(r"^## Log[ \t]*$", re.M)
_NEXT_SECTION = re.compile(r"^## ", re.M)
_HEADING = re.compile(r"^##(?!#)", re.M)


def _now(now: str | None) -> str:
    if now:
        return now
    from koi.board import now_str  # local import: koi.config imports this module
    return now_str()


def _line(value: Any) -> str:
    """One line of text; JSON/YAML booleans read as yes/no."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    return " ".join(str(value).split())


def _entries(raw: Any) -> list:
    if isinstance(raw, (str, dict)):
        return [raw]
    return raw if isinstance(raw, list) else []


def normalize(raw: Any, mode: str = "auto", role: str = "planner", now: str | None = None) -> list[dict]:
    """The planner's `questions` output as stored entries; at most MAX_QUESTIONS, never raises.
    A plain string (the old output) is a `wait` question without a default."""
    asked = _now(now)
    out: list[dict] = []
    for item in _entries(raw):
        if isinstance(item, str):
            item = {"text": item, "kind": "wait"}
        if not isinstance(item, dict):
            continue
        text = item.get("text") or item.get("question")
        if not isinstance(text, str) or not _line(text):
            continue
        default = _line(item.get("default"))
        kind = _line(item.get("kind")).lower()
        kind = _FORCED_KIND.get(mode) or (kind if kind in KINDS else "go")
        yes_no = _line(item.get("yes_no")).lower() in ("yes", "true") or default.casefold() in ("yes", "no")
        out.append({"id": f"Q{len(out) + 1}", "text": _line(text), "default": default, "kind": kind,
                    "yes_no": yes_no, "status": "open", "answer": "", "answered_at": "", "asked": asked,
                    "differs": False, "handled": False, "role": role})
        if len(out) == MAX_QUESTIONS:
            break
    return out


def questions(ticket: Any) -> list[dict]:
    """Copies of the ticket's questions; anything a hand edit broke (not a mapping with an id) is skipped."""
    raw = ticket.meta.get("questions")
    return [dict(q) for q in raw if isinstance(q, dict) and q.get("id")] if isinstance(raw, list) else []


def open_questions(ticket: Any) -> list[dict]:
    return [q for q in questions(ticket) if q.get("status") != "answered"]


def waiting(ticket: Any) -> list[dict]:
    """The open questions work has to wait for."""
    return [q for q in open_questions(ticket) if q.get("kind") == "wait"]


def waiting_since(ticket: Any) -> str | None:
    """When the oldest question still waited for was asked, or None."""
    return min((str(q["asked"]) for q in waiting(ticket) if q.get("asked")), default=None)


def _answered(q: dict, text: str | None, now: str) -> dict:
    default = _line(q.get("default"))
    value = _line(text) or default
    return {**q, "status": "answered", "answer": value, "answered_at": now,
            "differs": value.casefold() != default.casefold(), "handled": False}


def answer(qs: list[dict], qid: str, text: str | None = None, now: str | None = None) -> list[dict]:
    """A new list with question `qid` answered; no text means its default.
    KeyError for an unknown id, ValueError when it is already answered."""
    wanted = qid.strip().casefold()
    out = [dict(q) for q in qs]
    for i, q in enumerate(out):
        if str(q.get("id", "")).casefold() != wanted:
            continue
        if q.get("status") == "answered":
            raise ValueError(f"{q['id']} is already answered")
        out[i] = _answered(q, text, _now(now))
        return out
    raise KeyError(qid)


def answer_defaults(qs: list[dict], now: str | None = None) -> list[dict]:
    """A new list with every open question answered with its default."""
    at = _now(now)
    return [dict(q) if q.get("status") == "answered" else _answered(q, None, at) for q in qs]


def late_answers(ticket: Any) -> list[dict]:
    """`go` questions answered differently from the default that nobody has acted on yet."""
    return [q for q in questions(ticket) if q.get("kind") == "go" and q.get("status") == "answered"
            and q.get("differs") and not q.get("handled")]


def normalize_interview(raw: Any) -> list[dict]:
    """The self-interview as [{q, a, basis: found|guess, evidence}]; at most MAX_INTERVIEW, never raises."""
    out: list[dict] = []
    for item in _entries(raw):
        if not isinstance(item, dict) or not _line(item.get("q")):
            continue
        basis = _line(item.get("basis")).lower()
        out.append({"q": _line(item["q"]), "a": _line(item.get("a")),
                    "basis": basis if basis == "found" else "guess", "evidence": _line(item.get("evidence"))})
        if len(out) == MAX_INTERVIEW:
            break
    return out


def assumptions_md(qs: list[dict], assumptions: Any = None) -> str:
    """Body of `## Assumptions`: what work rests on. Open `wait` questions are not assumptions."""
    lines = []
    for q in qs:
        if q.get("status") == "answered":
            lines.append(f"- {q['id']} (answered): {q['text']} -> {q.get('answer') or '(no answer)'}")
        elif q.get("kind") == "go":
            lines.append(f"- {q['id']} (assumed): {q['text']} -> {q.get('default') or '(no default)'}")
    lines += [f"- {_line(a)}" for a in _entries(assumptions) if isinstance(a, str) and _line(a)]
    return "\n".join(lines)


def interview_md(interview: list[dict]) -> str:
    """Body of `## Decisions`: one bullet per self-interview question."""
    lines = []
    for e in interview:
        basis = f"{e['basis']}: {e['evidence']}" if e.get("evidence") else e["basis"]
        lines.append(f"- {e['q']} -> {e['a'] or '(no answer)'} ({basis})")
    return "\n".join(lines)


def set_section(body: str, heading: str, text: str) -> str:
    """Replace the `## heading` section, or insert it before `## Log` (else at the end). Empty text: no change."""
    if not text.strip():
        return body
    section = f"## {heading}\n" + _HEADING.sub("###", text.strip()) + "\n"
    found = re.search(rf"^## {re.escape(heading)}[ \t]*$", body, re.M)
    if found:
        following = _NEXT_SECTION.search(body, found.end())
        start, end = found.start(), following.start() if following else len(body)
    else:
        log = _LOG.search(body)
        start = end = log.start() if log else len(body)
    head, tail = body[:start].rstrip("\n"), body[end:]
    return (head + "\n\n" if head else "") + section + ("\n" + tail if tail else "")
