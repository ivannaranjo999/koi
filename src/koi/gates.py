"""Approval gates on the board: the question an approve stage asks, and the person's answer (T-464).

The ticket's front matter holds one gate, the latest:
`gate: {id: G1, stage, state, asked_at, checklist, text, run, head, ok, changed}`. States: `open`, `approved`, `answered` (`text` says
what to change; `handled` once the engine sent it on) and `closed` (the ticket left the stage without an answer).
`run` is the coding run and `head` the commit the question is
about, `ok` the last question a person said OK to (`{id, stage, head}`), `changed` what is different since then. This only writes meta: the engine alone changes the
status (`engine_parts/approvals.py`). Agents have no way here: no run result is ever copied into `gate`.
"""

from __future__ import annotations

from typing import Any

from koi import times
from koi.board import Board, Ticket


def current(t: Ticket) -> dict | None:
    """The ticket's latest gate, whatever its state; None when it never had a (readable) one."""
    g = t.meta.get("gate")
    return g if isinstance(g, dict) and g.get("id") and g.get("state") else None


def open_gate(t: Ticket) -> dict | None:
    """The gate that waits for the person now, else None. A paused ticket keeps its gate; one that was moved to
    another status does not wait any more, also before the engine has closed the gate."""
    g = current(t)
    return g if g and g["state"] == "open" and t.status in (g.get("stage"), "paused") else None


def new_gate(before: dict | None, stage: str, checklist: list | None, run: int | None, asked_at: str,
             head: str | None = None, changed: str = "") -> dict[str, Any]:
    """The next question of a ticket. Ids count up, so an old command never answers a newer question."""
    n = str((before or {}).get("id") or "")[1:]
    return {"id": f"G{int(n) + 1 if n.isdigit() else 1}", "stage": stage, "state": "open", "asked_at": asked_at,
            "checklist": list(checklist or []), "text": "", "run": run, "head": head, "ok": last_ok(before),
            "changed": changed}


def last_ok(g: dict | None) -> dict | None:
    """The last question of the ticket a person said OK to: this gate, or the one it remembers. `head` is None for an
    OK from before koi kept it."""
    if g and g["state"] == "approved":
        return {key: g.get(key) for key in ("id", "stage", "head")}
    return (g or {}).get("ok")


def waiting(board: Board, tid: str, gid: str | None) -> tuple[Ticket, dict]:
    t = board.get(tid)
    g, last = open_gate(t), current(t)
    if g and (gid is None or gid.strip().casefold() == str(g["id"]).casefold()):
        return t, g
    if g:
        raise ValueError(f"{t.id} has no open gate {gid}: it waits for your OK on {g['id']}")
    if last is None:
        raise ValueError(f"{t.id} does not wait for your OK")
    state = "closed" if last["state"] == "open" else last["state"]
    raise ValueError(f"{t.id} does not wait for your OK: {last['id']} is already {state}")


def approve(board: Board, tid: str, gid: str | None = None) -> str:
    """Say OK: the engine passes the ticket on. ValueError: nothing waits (or not `gid`)."""
    t, g = waiting(board, tid, gid)
    message = f"{g['id']} approved"
    board.update(t.id, log=f"human: {message}", gate={**g, "state": "approved"})
    return f"{t.id}: {message}"


def answer(board: Board, tid: str, text: str, gid: str | None = None) -> str:
    """Say what to change: the engine sends the ticket back to the agent with `text`. ValueError as in `approve`,
    and for an empty text."""
    t, g = waiting(board, tid, gid)
    text = (text or "").strip()
    if not text:
        raise ValueError(f"say what to change on {t.id} (to say OK: koi todo done {t.id} {g['id']})")
    message = f"{g['id']} answered: {' '.join(text.split())}"
    board.update(t.id, log=f"human: {message}", gate={**g, "state": "answered", "text": text})
    return f"{t.id}: {message}"


def commands(t: Ticket, g: dict) -> tuple[str, str]:
    """(say OK, send it back) as `koi` commands."""
    return f"koi todo done {t.id} {g['id']}", f'koi todo answer {t.id} {g["id"]} "what to change"'


def describe(t: Ticket) -> str:
    """One line: what a ticket in an approve stage waits for."""
    g = open_gate(t)
    if g is None:
        return "waits for your OK"  # koi asks, or acts on the answer, at its next tick
    ok, back = commands(t, g)
    return f"waits for your OK ({g['id']}): {ok}, or {back}"


def wait_note(t: Ticket) -> str:
    """`waits for your OK since <time token>` while a gate is open, else ''; `times.localize` it for people."""
    g = open_gate(t)
    if g is None:
        return ""
    since = times.token(g.get("asked_at"))
    return "waits for your OK" + (f" since {since}" if since else "")


def skip_refusal(t: Ticket) -> str:
    """Why `t` cannot be marked done by hand now (an open gate), else ''."""
    g = open_gate(t)
    if g is None:
        return ""
    return f"{t.id} waits for your OK: marking it done would skip the gate and the merge. To say OK: {commands(t, g)[0]}"


def question(t: Ticket, g: dict) -> str:
    """The notification that asks for the OK."""
    ok, back = commands(t, g)
    checks = [f"☐ {item}" for item in g.get("checklist") or []]
    changed = [g["changed"]] if g.get("changed") else []
    return "\n".join([f"{t.id} “{t.title}” waits for your OK ({g['id']})", *changed, *checks,
                      f"→ OK: {ok}", f"→ change something: {back}"])
