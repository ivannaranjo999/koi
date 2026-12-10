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


def check_setting(a: dict) -> tuple[str, Any]:
    """Validate an action's `setting` without writing. Returns (scope, typed value); raises ValueError.
    Secret settings are never applied this way (their values must not travel through tickets)."""
    from koi import paths, settings
    st = a.get("setting")
    if not isinstance(st, dict) or not st.get("key"):
        raise ValueError(f"action {a.get('id')} has no setting to apply")
    if "value" not in st:
        raise ValueError(f"the setting {st['key']} has no value")
    scope, name = st.get("scope") or "", st.get("name") or None
    s = settings.find(st["key"])
    if s.secret:
        raise ValueError(f"{s.key} is a secret: set it yourself with `koi config set`")
    settings._check_scope(s, scope)
    if scope == "project" and not (name and paths.project_config(name).exists()):
        raise ValueError(f"unknown project {name!r}")
    return scope, settings.validate(s, settings.parse(s, st["value"]))


def can_apply(a: dict) -> bool:
    try:
        check_setting(a)
        return True
    except Exception:
        return False


def apply(ticket, action_id: str) -> list[dict]:
    """Write the action's setting through the settings layer and return the ticket's actions with it
    resolved. Only for explicit human calls (`koi actions apply`, the dashboard button), never agents or the
    coordinator. ValueError (nothing written, action stays open) or KeyError (no such action)."""
    from koi import settings
    want = action_id.strip().upper()
    a = next((x for x in actions(ticket) if str(x["id"]).upper() == want), None)
    if a is None:
        raise KeyError(f"no action {action_id!r} on {ticket.id}")
    if a.get("status", "open") != "open":
        raise ValueError(f"action {a['id']} is already resolved")
    scope, value = check_setting(a)
    st = a["setting"]
    settings.set_value(scope, st.get("name") or None, st["key"], value)
    return resolve(ticket, want)
