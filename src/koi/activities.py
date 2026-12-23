"""What runs right now, AI agents and work without AI, as plain rows (T-441). Pure: no Board, Store or git.

`Engine.activities` (engine_parts/activity.py) builds the rows; the queue snapshot keeps them under `running`, and the
CLI and the dashboard only read that list. A kind is free text: a command stage is its own kind (its stage id)."""

from __future__ import annotations

from typing import Any

# kind of a background job, from its key `<prefix>:<id>`; any other prefix is its own kind
_KINDS = {"rules": "merge", "mcp": "mcp check"}

# what a card says while it runs; any other kind says its own name
_DOING = {"merge": "merging", "refresh": "updating branch", "deploy": "deploying"}


def kind_of(key: str) -> str:
    prefix = key.split(":", 1)[0]
    return _KINDS.get(prefix, prefix)


def doing(kind: str) -> str:
    return _DOING.get(kind, kind.replace("_", " "))


def row(key: str, kind: str, ticket_id: str | None = None, name: str = "", since: str | None = None,
        ai: bool = False, model: str | None = None) -> dict[str, Any]:
    """One running activity for one ticket, or for `name` when it belongs to no ticket. Rows with the same `key` are
    one piece of work (a merge of tickets that ship together)."""
    return {"key": key, "role": kind, "doing": doing(kind), "ticket_id": ticket_id, "name": name or key,
            "since": since, "ai": ai, "model": (model or "?") if ai else "no AI"}


def is_ai(r: dict[str, Any]) -> bool:
    """Also for a row without `ai` (a snapshot of an older koi)."""
    return bool(r["ai"]) if "ai" in r else r.get("model") not in (None, "", "no AI")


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
            out.setdefault(str(r["id"]), {"kind": kind, "label": r.get("doing") or doing(kind), "since": r.get("since")})
    return out
