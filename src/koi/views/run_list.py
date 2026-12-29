"""`koi get runs`: recent runs as a table, and as rows for scripts."""
from __future__ import annotations

from koi import textfmt


def rows(runs) -> list[dict]:
    """The fields of `-o json|yaml`; the times are the stored ISO times."""
    return [{"id": r["id"], "ticket": r["ticket_id"], "role": r["role"], "model": r["model"], "status": r["status"],
             "outcome": r["outcome"], "cost_usd": r["cost_usd"], "turns": r["num_turns"], "started_at": r["started_at"],
             "ended_at": r["ended_at"]} for r in runs]


def render(runs) -> str:
    return textfmt.table(["RUN", "TICKET", "ROLE", "STATUS", "COST", "STARTED"],
                         [(r["id"], r["ticket_id"], r["role"], f"{r['status']}, {r['outcome'] or '-'}",
                           textfmt.usd(r["cost_usd"]), textfmt.when(r["started_at"])) for r in runs], right=[0, 4])
