"""Events for people: RECENT of `koi status` (what a person cares about, in a few words) and `koi logs --events` (all)."""
from __future__ import annotations

import re

from koi import reason_words
from koi.textfmt import plain, table, when

READ = 200  # events of the kinds below read for a handful of lines: repeats are folded
_RUN = re.compile(r"([\w-]+) run \d+(?:: ([\w ]+?) \()?")
_FAILED = ("failed", "timeout", "no_result", "bad_output", "max_turns", "error")
_SILENT = ("max_turns_continue", "needs_human", "limit")  # it goes on, or another event says it
_FIXED = {"done": "merged", "needs_human": "needs you", "human_action": "needs you", "resume": "resumed",
          "pause": "paused", "infra": "paused: no docker", "ai_outage": "AI service down",
          "release_failed": "release failed"}
KINDS = ("run_started", "run_finished", "release", "deploy_ok", "deploy_failed", *_FIXED)


def words(kind: str, message: str) -> str:
    """The event in a few words; "" for one that says nothing to a person."""
    if kind in _FIXED:
        return _FIXED[kind]
    if kind in ("run_started", "run_finished"):
        m = _RUN.match(message)
        role = f"{m[1]} " if m else ""
        if kind == "run_started":
            return f"{role}started"
        outcome = (m and m[2]) or "success"
        if outcome in _SILENT:
            return ""
        return role + ("done" if outcome == "success" else "failed" if outcome in _FAILED else reason_words.plain_code(outcome))
    if kind == "release":
        tag = re.search(r"\breleased (?:as )?(\S+)", message)
        return f"released {tag[1]}" if tag else "released"
    env = re.search(r": deploy\b.*? to (\S+) failed" if kind == "deploy_failed" else r"^[^:]+: ([^:]+):", message)
    name = f" {env[1]}" if env else ""
    return f"deploy{name} failed" if kind == "deploy_failed" else f"deployed{name}"


def recent(store, n: int = 5) -> list[tuple[str, str, str]]:
    """(time, ticket, words) of the last `n` things that happened, newest last; repeats are one row with a count."""
    rows: dict[tuple[str, str], list] = {}
    for e in store.events(READ, KINDS):
        if text := words(e["kind"], e["message"] or ""):
            rows.setdefault((e["ticket_id"] or "-", text), [e["ts"], 0])[1] += 1
    out = [(when(ts), tid, plain(text) + (f" x{count}" if count > 1 else "")) for (tid, text), (ts, count) in rows.items()]
    return out[:n][::-1]


def full(store, n: int, ticket: str | None = None) -> str:
    """`koi logs --events`: the last `n` events of every kind with their whole text, newest last; "" without any."""
    rows = [(when(e["ts"]), e["ticket_id"] or "-", e["kind"], plain(" ".join((e["message"] or "").split())))
            for e in reversed(store.events(n, ticket_id=ticket))]
    return table(["TIME", "TICKET", "KIND", "EVENT"], rows, right=[], wrap=[3]) if rows else ""
