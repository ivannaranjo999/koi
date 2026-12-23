"""Compare pipelines by bounces, reverts and cost (no AI): finished tickets grouped by the `pipeline` label.

A unit is a ticket, or a split parent with all its parts; it belongs to the pipeline of its top ticket."""

from __future__ import annotations

import re

from koi import gitops

UNLABELLED = "standard (unlabelled)"  # `standard` was the only default before tickets were labelled
_REVERT = re.compile(r'^Revert "(T-\d+)\b')  # what `git revert` writes for koi's "T-xxx: ..." commits


def units(tickets) -> dict[str, list]:
    """Top ticket id -> the ticket and all its parts (parts of parts included)."""
    by_id = {t.id: t for t in tickets}
    out: dict[str, list] = {}
    for t in tickets:
        top, seen = t, {t.id}
        while True:
            up = by_id.get(str(top.meta.get("parent") or ""))
            if up is None or up.id in seen:
                break
            top = up
            seen.add(up.id)
        out.setdefault(top.id, []).append(t)
    return out


def reverted_ids(repo, work_branch) -> list[str] | None:
    """One ticket id per revert commit on the work branch; None when the repo or branch is not reachable."""
    if repo is None or not work_branch:
        return None
    try:
        log = gitops.git("log", "--format=%s", work_branch, "--", cwd=repo)
    except (gitops.GitError, OSError):
        return None
    return [m.group(1) for m in (_REVERT.match(line) for line in log.splitlines()) if m]


def compare(rows, tickets, selected: set[str], reverted: list[str] | None) -> dict:
    """Per pipeline numbers of the done units that have a run of a `selected` ticket. `rows` are all finished
    runs, so a unit's cost is its whole cost, also the part spent before the period."""
    spent: dict[str, list[float]] = {}
    for r in rows:
        spent.setdefault(r["ticket_id"], []).append(float(r["cost_usd"] or 0))
    groups: dict[str, list] = {}
    for top, members in units(tickets).items():
        head = next(t for t in members if t.id == top)
        ids = {t.id for t in members}
        if head.status == "done" and ids & selected:
            groups.setdefault(str(head.meta.get("pipeline") or UNLABELLED), []).append(members)
    out = {}
    for name, group in sorted(groups.items()):
        n = len(group)
        members = [t for unit in group for t in unit]
        ids = {t.id for t in members}
        costs = [c for i in ids for c in spent.get(i, [])]

        def avg(key):
            return sum(int(t.meta.get(key) or 0) for t in members) / n

        out[name] = {"tickets": n, "cost": sum(costs), "avg_cost": sum(costs) / n, "runs_per_ticket": len(costs) / n,
                     "bounces": avg("bounces"), "docs_bounces": avg("docs_bounces"), "replans": avg("replans"),
                     "reverts": None if reverted is None else sum(1 for i in reverted if i in ids)}
    return out


def report(store, board, repo, since_iso: str | None = None, work_branch: str | None = None) -> dict:
    from koi.overhead import _runs  # here: overhead imports this module

    if board is None:
        return {}
    rows = _runs(store, None)
    selected = {r["ticket_id"] for r in _runs(store, since_iso)}
    return compare(rows, board.tickets(), selected, reverted_ids(repo, work_branch))


HEADERS = ["PIPELINE", "TICKETS", "$/TICKET", "RUNS/TICKET", "BOUNCES", "DOCS BOUNCES", "REPLANS", "REVERTS"]
TITLE = "Pipelines (done tickets; a split parent and its parts count as one)"


def table_rows(rep: dict) -> list[tuple]:
    return [(name, g["tickets"], f"${g['avg_cost']:.2f}", f"{g['runs_per_ticket']:.1f}", f"{g['bounces']:.1f}",
             f"{g['docs_bounces']:.1f}", f"{g['replans']:.1f}", "n/a" if g["reverts"] is None else g["reverts"])
            for name, g in rep.items()]


def report_text(rep: dict) -> str:
    """The plain table ("" when no ticket qualifies)."""
    if not rep:
        return ""
    rows = [HEADERS] + [[str(c) for c in r] for r in table_rows(rep)]
    widths = [max(len(r[i]) for r in rows) for i in range(len(HEADERS))]
    return "\n".join([TITLE] + ["  " + "  ".join(c.ljust(w) for c, w in zip(r, widths)).rstrip() for r in rows])
