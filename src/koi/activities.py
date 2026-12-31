"""What runs right now, AI agents and work without AI, as plain rows. Pure: no Board, Store or git.

`Engine.activities` (engine_parts/activity.py) builds the rows; the queue snapshot keeps them under `running`, and the
CLI and the dashboard only read that list. A kind is free text: a command stage is its own kind (its stage id)."""

from __future__ import annotations

from typing import Any

from koi.feed import elapsed

# kind of a background job, from its key `<prefix>:<id>`; any other prefix is its own kind
_KINDS = {"rules": "merge", "mcp": "mcp check"}

# the plain words of each kind of work without AI (docs/queue.md); any other kind says its own name
_DOING = {"merge": "merging", "refresh": "refreshing branch", "deploy": "deploying",
          "sweep": "test sweep", "release": "release tests"}
# background jobs whose key says more than their kind: both count as a merge
_JOB_DOING = {"merge": "merge tests", "rules": "resolving conflicts (rules)"}
NO_AI = "no AI"
# the words after "koi is …" for work whose own words do not follow that; any other work is "running <words>"
_VERBS = {"merging": "merging", "refreshing branch": "refreshing a branch", "deploying": "deploying",
          "test sweep": "running a test sweep", "resolving conflicts (rules)": "resolving conflicts",
          "job": "running a background job"}


def kind_of(key: str) -> str:
    prefix = key.split(":", 1)[0]
    return _KINDS.get(prefix, prefix)


def doing(kind: str, key: str = "", ai: bool = False) -> str:
    """The plain words for one piece of work. A run without AI is a command stage; `kind` is its stage id."""
    name, prefix = kind.replace("_", " "), key.split(":", 1)[0]
    if ai:
        return name
    if prefix == "run":
        return f"command stage: {name}"
    return _JOB_DOING.get(prefix) or _DOING.get(kind, name)


def row(key: str, kind: str, ticket_id: str | None = None, name: str = "", since: str | None = None,
        ai: bool = False, model: str | None = None) -> dict[str, Any]:
    """One running activity for one ticket, or for `name` when it belongs to no ticket. Rows with the same `key` are
    one piece of work (a merge of tickets that ship together)."""
    return {"key": key, "role": kind, "doing": doing(kind, key, ai), "ticket_id": ticket_id, "name": name or key,
            "since": since, "ai": ai, "model": (model or "?") if ai else NO_AI}


def is_ai(r: dict[str, Any]) -> bool:
    """Also for a row without `ai` (a snapshot of an older koi)."""
    return bool(r["ai"]) if "ai" in r else r.get("model") not in (None, "", NO_AI)


def label(r: dict[str, Any], unicode: bool = True) -> str:
    """`merge tests · no AI`: the one label of work without AI, on every surface. The time it takes so far comes after
    it: the browser adds it from `since`, the terminal with `label_for`. Also reads rows of an older koi."""
    words = r.get("doing") or doing(str(r.get("role") or "job"))
    return f"{words}{' · ' if unicode else ', '}{NO_AI}"


def verb(r: dict[str, Any]) -> str:
    """`running merge tests`: what koi does, for the sentence of the Pond."""
    words = r.get("doing") or doing(str(r.get("role") or "job"))
    stage = words.removeprefix("command stage: ")
    if stage != words:
        return f"running the command stage {stage}"
    return _VERBS.get(words, f"running {words}")


def label_for(r: dict[str, Any], unicode: bool = True) -> str:
    """The label for the terminal: `merge tests · no AI · 4 min`; without the time when koi does not know it."""
    took = elapsed(r.get("since"), None)
    return label(r, unicode) + ("" if took == "-" else f"{' · ' if unicode else ', '}{took}")


def agents(rows: list[dict[str, Any]]) -> int:
    return sum(1 for r in rows if is_ai(r))


def work(rows: list[dict[str, Any]]) -> dict[str, int]:
    """{kind: number of activities} of the work without AI, in the order of `rows`."""
    keys: dict[str, set] = {}
    for n, r in enumerate(rows):
        if not is_ai(r):
            keys.setdefault(str(r.get("role") or "job"), set()).add(r.get("key") or n)
    return {kind: len(k) for kind, k in keys.items()}


def work_text(counts: Any) -> str:
    """`1 check, 2 merges`; empty when nothing runs without AI."""
    def many(kind: str, n: int) -> str:
        kind = kind.replace("_", " ")
        return kind if n == 1 else kind + ("es" if kind.endswith(("s", "sh", "ch", "x")) else "s")

    return ", ".join(f"{n} {many(str(k), n)}" for k, n in counts.items()) if isinstance(counts, dict) else ""


def badges(running: Any) -> dict[str, dict[str, Any]]:
    """Ticket id -> {kind, label, since} of its work without AI, from the `running` rows of a queue snapshot."""
    out: dict[str, dict[str, Any]] = {}
    for r in running if isinstance(running, list) else []:
        if isinstance(r, dict) and not is_ai(r) and r.get("ticket", r.get("id")):
            kind = str(r.get("role") or "job")
            out.setdefault(str(r["id"]), {"kind": kind, "label": label(r), "since": r.get("since")})
    return out
