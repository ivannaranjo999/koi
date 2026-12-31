"""Which limit makes a ticket wait: its wording, and the one that matters most. Pure, no AI.

`reason` builds the text of every limit hold (with the config key that changes it, when there is one) and `summary` picks the main
limit from a tick's reasons. `koi status`, `koi get tickets --queue` and the dashboard all read `summary`, so they
cannot name different causes. See docs/queue.md."""

from __future__ import annotations

from typing import Any, Iterable

SETTING = {"role_limit": "roles.{role}.max_parallel",
           "no_slot": "billing.max_parallel", "agents_total": "max_agents_total",
           "same_files": "limits.max_same_file"}
LABEL = {"role_limit": "Role limit", "wip_full": "Merging limit",
         "no_slot": "Agent limit", "agents_total": "Agent limit of all projects",
         "same_files": "Same-file cap"}
# Other waits a setting changes; they have no number to count, so they are no limits for `held` and `summary`.
_WAIT_SETTING = {"usage_slow": "billing.pace", "usage_gate": "billing.pace", "yours_first": "billing.pace",
                 "ticket_budget": "billing.per_ticket_usd",
                 "auto_merge_off": "git.auto_merge", "release_wait": "git.release"}
# Waits that end by themselves when usage or budget is there again: nothing else holds the ticket.
WAITS_FOR_TOKENS = frozenset({"usage_gate", "tool_gate", "yours_first"})
# Limits that keep an agent from starting, strongest first. Within a tier the one that holds most tickets leads.
_TIER = {"docker_gate": 0, "ai_outage": 0, "role_limit": 1, "same_files": 1, "wip_full": 1, "no_slot": 1, "agents_total": 1,
         "usage_slow": 1, "tool_gate": 1, "image_rebuild": 1, "resolver_reserved": 1, "pingpong": 1}


def reason(code: str, used: int | None = None, limit: int | None = None, role: str = "") -> dict[str, Any]:
    """`text`, `clears_when` and `data` of a limit hold, for `Engine._hold(code, tid=..., **reason(...))`.
    `yours_first` has no number to count."""
    text, clears = {
        "role_limit": (f"{role} limit: {used}/{limit} running", f"when a {role} run ends"),
        "wip_full": (f"{used} tickets wait in Merging, limit {limit}", "when the Merging queue shrinks"),
        "no_slot": (f"all {limit} agent slots are busy", "when an agent finishes"),
        "agents_total": (f"{used} of {limit} agents in use (all projects)", "when an agent finishes"),
        "yours_first": ("your tickets first while usage is tight", "when usage is back on pace"),
    }[code]
    setting = SETTING.get(code, "").format(role=role)
    data = {**({} if limit is None else {"used": used, "limit": limit}), **({"setting": setting} if setting else {})}
    if role:
        data["role"] = role
    return {"text": f"{text} ({setting})" if setting else text, "clears_when": clears, "data": data}


def setting_of(reason: dict[str, Any], gate_setting: str | None = None) -> str:
    """The config key that changes a wait (a queue reason as a dict), "" when no setting does. `gate_setting`: the key
    the budget gate names now, which is more exact than the usual one of a usage wait."""
    code, data = str(reason.get("code") or ""), reason.get("data")
    data = data if isinstance(data, dict) else {}
    if data.get("setting") or data.get("settings"):
        return str(data.get("setting") or data["settings"][0])
    if code in ("usage_slow", "usage_gate") and gate_setting:
        return gate_setting
    key = SETTING.get(code) or _WAIT_SETTING.get(code, "")
    return key if "{role}" not in key else key.format(role=data["role"]) if data.get("role") else ""


def held(reasons: Iterable, project: str = "") -> list[dict[str, Any]]:
    """The limit holds of one tick as JSON-able facts, one per code and role, with how many tickets each holds.
    `project` is named in the summary; leave it empty when koi runs only one."""
    out: dict[tuple, dict[str, Any]] = {}
    for r in reasons:
        if r.code not in SETTING and r.code not in _TIER:
            continue
        role = str(r.data.get("role") or "")
        e = out.setdefault((r.code, role), {
            "code": r.code, "project": project, "role": role, "used": r.data.get("used"), "limit": r.data.get("limit"),
            "setting": r.data.get("setting") or SETTING.get(r.code, "").format(role=role), "text": r.text, "count": 0,
            **({"headline": r.data["headline"]} if r.data.get("headline") else {})})
        e["count"] += len(r.tickets)
    return list(out.values())


def _numbers(entries: list[dict[str, Any]]) -> str:
    """`reviewer 1/1, builder 2/2 (roles.<role>.max_parallel)`; without numbers the first reason's own text."""
    if any(e.get("limit") is None for e in entries):
        return str(entries[0].get("text") or "")
    parts = [" ".join(x for x in (e.get("project"), e.get("role"), f"{e.get('used')}/{e['limit']}") if x)
             for e in sorted(entries, key=lambda e: (str(e.get("project")), str(e.get("role"))))]
    settings = {e["setting"] for e in entries}
    key = settings.pop() if len(settings) == 1 else SETTING.get(entries[0]["code"], "").format(role="<role>")
    return ", ".join(parts) + (f" ({key})" if key else "")


def summary(entries: Any) -> dict[str, Any] | None:
    """The main limit of `held` facts: `code`, `label`, `text` (label and numbers), `count` (tickets it holds),
    `settings` and `also` (labels of the other limits). None when no limit holds a ticket."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for e in entries if isinstance(entries, list) else []:
        if isinstance(e, dict) and e.get("code"):
            groups.setdefault(str(e["code"]), []).append(e)
    if not groups:
        return None
    count = {c: sum(int(e.get("count") or 0) for e in es) for c, es in groups.items()}
    order = sorted(groups, key=lambda c: (_TIER.get(c, 9), -count[c], c))

    def label(code: str) -> str:
        from koi.queue import info  # lazy: queue imports this module
        return LABEL.get(code) or info(code).title

    main = groups[order[0]]
    name = label(order[0]) + ("s" if order[0] == "role_limit" and len({e.get("role") for e in main}) > 1 else "")
    return {"code": order[0], "label": name, "text": f"{name}: {_numbers(main)}", "count": count[order[0]],
            "headline": main[0].get("headline") or "",  # the short sentence of a budget slow-down
            "settings": sorted({e["setting"] for e in main if e.get("setting")}),
            "also": [label(c) for c in order[1:] if c in LABEL]}
