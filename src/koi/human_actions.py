"""Things an agent says only a human can do (`human_actions` in result.json). Pure functions, no AI.

Stored in the ticket's front matter as `human_actions`: a list of dicts with `id` (A1, A2, ...), `what`, `why`,
`how`, `blocking`, `role`, `roles`, `status` (`open` or `resolved`) and an optional `setting` {scope,name,key,value}.
`roles` lists every role that asked for the action; `role` is its first one (older tickets have only `role`)."""
from __future__ import annotations

import re
from typing import Any

MAX_ACTIONS = 20
SIMILAR = 0.6  # token-set Jaccard at or above this makes two open actions the same one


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
                 "role": role, "roles": [role] if role else [], "status": "open"}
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


def roles_of(a: dict) -> list[str]:
    """Every role that asked for `a`; falls back to its single `role` for tickets written before `roles`."""
    r = a.get("roles")
    if isinstance(r, list):
        return [str(x) for x in r if x]
    return [str(a["role"])] if a.get("role") else []


def _words(text: str) -> set[str]:
    """Lowercase words with punctuation and whitespace dropped."""
    return set(re.sub(r"[\W_]+", " ", text.lower()).split())


def same_action(a: dict, b: dict) -> bool:
    """Two actions are one when their settings are equal (or both absent) and their `what` texts have a
    token-set Jaccard similarity of at least SIMILAR. Equal normalized texts always pass."""
    if (a.get("setting") or None) != (b.get("setting") or None):
        return False
    wa, wb = _words(str(a.get("what", ""))), _words(str(b.get("what", "")))
    if not wa or not wb:
        return wa == wb
    return len(wa & wb) / len(wa | wb) >= SIMILAR


def merge(ticket, new: list[dict]) -> tuple[list[dict], list[dict], list[tuple[dict, str]]]:
    """(all actions, really new ones, merged into an open action as (action, newly added role or "")).

    A new action that is the same as an open one (`same_action`) adds its role to that action's `roles` and
    ORs its `blocking`; the original text stays. Nothing changes when the role is already listed. Resolved
    actions never match. New ids continue after the existing ones. Pure: never writes the ticket."""
    cur = [dict(a) for a in actions(ticket)]
    n = len(cur)
    added: list[dict] = []
    merged: list[tuple[dict, str]] = []
    for a in new:
        role = str(a.get("role") or "")
        hit = next((x for x in cur if x.get("status", "open") == "open" and same_action(x, a)), None)
        if hit is not None:
            roles = roles_of(hit)
            new_role = role if role and role not in roles else ""
            blocking_now = a.get("blocking") is True and hit.get("blocking") is not True
            if new_role or blocking_now:
                hit["roles"] = roles + ([new_role] if new_role else [])
                if blocking_now:
                    hit["blocking"] = True
                merged.append((hit, new_role))
            continue
        n += 1
        rec = {**a, "id": f"A{n}", "roles": roles_of(a)}
        cur.append(rec)
        added.append(rec)
    return cur, added, merged


def resolve(ticket, action_id: str) -> list[dict]:
    """The ticket's actions with `action_id` resolved. KeyError if there is no such action."""
    want = action_id.strip().upper()
    cur = actions(ticket)
    if not any(str(a["id"]).upper() == want for a in cur):
        raise KeyError(f"no action {action_id!r} on {ticket.id}")
    return [{**a, "status": "resolved"} if str(a["id"]).upper() == want else a for a in cur]


def describe(a: dict) -> str:
    roles = roles_of(a)
    return (f"{a['id']}{' [blocking]' if a.get('blocking') else ''} {a.get('what', '')}"
            + (f" ({', '.join(roles)})" if roles else ""))


def check_setting(a: dict) -> tuple[str, Any]:
    """Validate an action's `setting` without writing. Returns (scope, typed value); raises ValueError.
    Secret settings are never applied this way (their values must not travel through tickets), nor are
    `settings_sections.OWNER_ONLY` ones, whose commands run on the host."""
    from koi import paths, settings, settings_sections
    st = a.get("setting")
    if not isinstance(st, dict) or not st.get("key"):
        raise ValueError(f"action {a.get('id')} has no setting to apply")
    if "value" not in st:
        raise ValueError(f"the setting {st['key']} has no value")
    scope, name = st.get("scope") or "", st.get("name") or None
    s = settings.find(st["key"])
    if s.secret:
        raise ValueError(f"{s.key} is a secret: set it yourself with `koi config set`")
    if s.key in settings_sections.OWNER_ONLY:
        raise ValueError(settings_sections.OWNER_ONLY[s.key].REFUSAL)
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


def command(tid: str, a: dict) -> str:
    """What a person runs once an action is done: `koi approve`, which writes the action's setting when it has one. A
    setting koi must not or cannot write is set by hand, then the row comes off the list."""
    verb = "delete todo" if a.get("setting") and not can_apply(a) else "approve"
    return f"koi {verb} {tid} {a['id']}"


def apply(ticket, action_id: str) -> list[dict]:
    """Write the action's setting through the settings layer and return the ticket's actions with it
    resolved. Only for explicit human calls (`koi approve`, the dashboard button), never agents or the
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
