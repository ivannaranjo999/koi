"""Things an agent says only a human can do (`human_actions` in result.json). Pure functions, no AI.

Stored in the ticket's front matter as `human_actions`: a list of dicts with `id` (A1, A2, ...), `what`, `why`,
`how`, `blocking`, `role`, `status` (`open` or `resolved`) and an optional `setting` {scope,name,key,value}."""
from __future__ import annotations

from typing import Any

MAX_ACTIONS = 20


def _s(v: Any) -> str:
    return v.strip() if isinstance(v, str) else ""


def _setting(raw: Any) -> dict | None:
    if not isinstance(raw, dict):
        return None
    out = {k: str(raw[k]) for k in ("scope", "name", "key") if raw.get(k) not in (None, "")}
    if "value" in raw and isinstance(raw["value"], (str, int, float, bool)):
        out["value"] = str(raw["value"])
    return out if out.get("key") or out.get("name") else None


def normalize(raw: Any, role: str = "") -> list[dict]:
    """Clean the raw `human_actions` of a result.json. Drops malformed entries, never raises."""
    if not isinstance(raw, list):
        return []
    out: list[dict] = []
    for item in raw[:MAX_ACTIONS]:
        try:
            if not isinstance(item, dict) or not _s(item.get("what")):
                continue
            a = {"id": f"A{len(out) + 1}", "what": _s(item["what"]), "why": _s(item.get("why")),
                 "how": _s(item.get("how")), "blocking": item.get("blocking") is True,
                 "role": role, "status": "open"}
            s = _setting(item.get("setting"))
            if s:
                a["setting"] = s
            out.append(a)
        except Exception:
            continue
    return out


def actions(ticket) -> list[dict]:
    raw = ticket.meta.get("human_actions")
    return [a for a in raw if isinstance(a, dict) and a.get("id")] if isinstance(raw, list) else []


def open_actions(ticket) -> list[dict]:
    return [a for a in actions(ticket) if a.get("status", "open") == "open"]


def blocking_open(ticket) -> list[dict]:
    return [a for a in open_actions(ticket) if a.get("blocking")]


def merge(ticket, new: list[dict]) -> tuple[list[dict], list[dict]]:
    """(all actions, the really new ones). Dedupes on `what`; new ids continue after the existing ones."""
    cur = actions(ticket)
    seen = {a.get("what") for a in cur}
    n = len(cur)
    added = []
    for a in new:
        if a["what"] in seen:
            continue
        seen.add(a["what"])
        n += 1
        added.append({**a, "id": f"A{n}"})
    return cur + added, added


def resolve(ticket, action_id: str) -> list[dict]:
    """The ticket's actions with `action_id` resolved. KeyError if there is no such action."""
    want = action_id.strip().upper()
    cur = actions(ticket)
    if not any(str(a["id"]).upper() == want for a in cur):
        raise KeyError(f"no action {action_id!r} on {ticket.id}")
    return [{**a, "status": "resolved"} if str(a["id"]).upper() == want else a for a in cur]


def describe(a: dict) -> str:
    return f"{a['id']}{' [blocking]' if a.get('blocking') else ''} {a.get('what', '')}"
