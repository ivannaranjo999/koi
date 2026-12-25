"""House rules that agents propose and a person accepts or dismisses (T-472). No AI.

An agent lists them in result.json as `house_rules_proposed: [{name, text, why}]`. Each one is a key of its own in the
project store (`rule_proposal:<name>`), so the supervisor (records) and the CLI or dashboard (decide) never overwrite
each other. A name is asked once: koi drops a proposal whose name was proposed before, whatever the answer was.
"""
from __future__ import annotations

import datetime as dt
import json
from typing import Any

from koi import house_rules

TICKET = "RULES"  # pseudo ticket id of the proposals in Needs you
KEY = "rule_proposal:"
MAX_PER_RUN = 3
MAX_WHY = 500


def _one_line(text: str) -> str:
    text = " ".join(text.split())
    if not text.isprintable():  # it is shown in a terminal and read by every later run
        raise ValueError("control characters")
    return text


def normalize(raw: Any) -> list[dict]:
    """The usable proposals of a result, at most `MAX_PER_RUN`; malformed ones and repeated names are dropped."""
    out: dict[str, dict] = {}
    for item in raw if isinstance(raw, list) else []:
        try:
            rule = house_rules.check(item["name"].strip(), item["text"])
            why = item.get("why")
            new = {"id": rule.name, "text": _one_line(rule.text),
                   "why": _one_line(why)[:MAX_WHY] if isinstance(why, str) else ""}
        except (ValueError, TypeError, KeyError, AttributeError):
            continue
        out.setdefault(rule.name, new)
    return list(out.values())[:MAX_PER_RUN]


def record(cfg, store, ticket: str, role: str, raw: Any) -> list[dict]:
    """Store the proposals of one run; returns the new ones. A name that is a rule or was proposed before is dropped."""
    found = normalize(raw)
    if not found:
        return []
    rules = {r.name for r in house_rules.load(cfg)[0]}
    new = [p for p in found if p["id"] not in rules and store.get(KEY + p["id"]) is None]
    for p in new:
        p.update(ticket=ticket, role=role, at=dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), status="open")
        store.set(KEY + p["id"], json.dumps(p))
    return new


def open_items(store) -> list[dict]:
    """The proposals nobody decided yet, oldest first."""
    items = []
    for value in store.state_prefix(KEY).values():
        try:
            p = json.loads(value)
            if p["status"] == "open":
                items.append({k: str(p[k]) for k in ("id", "text", "why", "ticket", "role", "at", "status")})
        except (ValueError, TypeError, KeyError):  # a damaged entry must not hide the others
            continue
    return sorted(items, key=lambda p: (p["at"], p["id"]))


def commands(name: str) -> tuple[str, str]:
    """(accept, dismiss) as commands."""
    return f"koi todo apply {TICKET} {name}", f"koi todo done {TICKET} {name}"


def todo_rows(cfg, store) -> list[dict]:
    """The open proposals as items of Needs you. One whose name a person added as a rule meanwhile is settled."""
    items = open_items(store)
    rules = {r.name for r in house_rules.load(cfg)[0]} if items else set()
    rows = []
    for p in items:
        if p["id"] in rules:
            continue
        accept, dismiss = commands(p["id"])
        by = f"proposed by {p['role']} on {p['ticket']}"
        rows.append({**p, "blocking": False, "what": f"new house rule? {p['text']}",
                     "why": f"{p['why']} ({by})" if p["why"] else by,
                     "how": f"{accept} (accept: every agent follows it) or {dismiss} (dismiss: never asked again)"})
    return rows


def message(p: dict) -> str:
    """The notification of a new proposal."""
    accept, dismiss = commands(p["id"])
    return (f"{p['ticket']}: {p['role']} proposes the house rule {p['id']}: {p['text']}"
            + (f"\nWhy: {p['why']}" if p["why"] else "") + f"\nAccept: {accept}\nDismiss: {dismiss}")


def find(store, name: str) -> dict:
    """The open proposal `name`; KeyError when there is none."""
    for p in open_items(store):
        if p["id"] == name.lower():
            return p
    raise KeyError(f"no open rule proposal {name!r}")


def _decide(store, p: dict, status: str) -> None:
    store.set(KEY + p["id"], json.dumps({**p, "status": status}))


def accept(cfg, store, name: str) -> dict:
    """Make the proposal a house rule. When `house_rules.add` refuses (20 rules already), it stays open."""
    p = find(store, name)
    house_rules.add(cfg, p["id"], p["text"])
    _decide(store, p, "accepted")
    return p


def dismiss(store, name: str) -> dict:
    p = find(store, name)
    _decide(store, p, "dismissed")
    return p
