"""Which tickets share files (`touches`), and which must wait for a file (`limits.max_same_file`). No AI, no Store.

Used by the scheduler and by views. The dashboard container has no repo, so an unreadable repo is not an error."""

from __future__ import annotations

from koi import gitops, ticket_ids
from koi.engine_parts.common import HOLDING_STATUSES, _norm_path, holding_statuses, touches_overlap

SHOWN_FILES = 2  # files a wait sentence names before "+N more"


def _is_union(repo, path: str) -> bool:
    """`is_union_file`, but False when the repo cannot be read (the dashboard container mounts only ~/.koi).
    CHANGELOG.md is still recognised without git; other union files are then treated as ordinary files."""
    try:
        return gitops.is_union_file(repo, path)
    except (OSError, gitops.GitError):
        return path == "CHANGELOG.md"


def effective_touches(repo, t) -> list[str]:
    """A ticket's `touches` without literal union-merge files (CHANGELOG.md): those never conflict."""
    out = []
    for p in t.touches:
        if any(c in p for c in "*?[") or not _is_union(repo, p.strip().lstrip("./") or p):
            out.append(p)
    return out


def _holds(t, workflow=None) -> bool:
    """The ticket has a branch koi is working on or about to merge. One that waits for a person does not hold its
    files: that could take days."""
    building = holding_statuses(workflow) if workflow is not None else HOLDING_STATUSES
    return bool(t.meta.get("branch")) and (t.status in building or t.status == "ready_to_merge")


def shares_with(repo, tickets: list, t, workflow=None) -> dict[str, list[str]]:
    """In-flight tickets (branch, from building to Merging) whose touches overlap `t`'s: {id: [files]}."""
    mine = effective_touches(repo, t)
    out: dict[str, list[str]] = {}
    for o in tickets:
        if o.id == t.id or not _holds(o, workflow):
            continue
        theirs = effective_touches(repo, o)
        files = [_norm_path(p) for p in mine if touches_overlap([p], theirs)]
        if files:
            out[o.id] = files
    return out


def shares_lines(repo, tickets: list, t, workflow=None) -> list[str]:
    return [f"shares {', '.join(files)} with {oid} (will merge)"
            for oid, files in shares_with(repo, tickets, t, workflow).items()]


def holders(cfg, tickets: list) -> list[tuple[str, list[str]]]:
    """`(ticket id, files)` of every ticket that holds its files now."""
    found = [(t.id, effective_touches(cfg.repo, t)) for t in tickets if t.touches and _holds(t, cfg.workflow)]
    return [(tid, files) for tid, files in found if files]


def lands_with_or_after(tickets: list, tid: str) -> set[str]:
    """The tickets `tid` cannot merge without: its `ships_with` group (both directions) and what any of them depends
    on, transitively. Such a ticket must never wait for `tid`'s files: both would wait forever."""
    links: dict[str, set[str]] = {}
    for t in tickets:
        links.setdefault(t.id, set()).update(t.ships_with, t.depends_on)
        for partner in t.ships_with:
            links.setdefault(partner, set()).add(t.id)
    seen, todo = {tid}, [tid]
    while todo:
        new = links.get(todo.pop(), set()) - seen
        seen |= new
        todo += new
    return seen - {tid}


def blockers(tid: str, files: list[str], held: list[tuple[str, list[str]]], cap: int,
             tickets: list) -> dict[str, list[str]]:
    """The entries of `files` that `cap` or more other tickets hold: {entry: [holder ids]}. Empty: `tid` may start."""
    others = [(hid, theirs) for hid, theirs in held if hid != tid and touches_overlap(files, theirs)]
    others = [(hid, theirs) for hid, theirs in others if tid not in lands_with_or_after(tickets, hid)]
    out: dict[str, list[str]] = {}
    for f in files:
        ids = [hid for hid, theirs in others if touches_overlap([f], theirs)]
        if len(ids) >= max(1, cap):
            out[_norm_path(f)] = ids
    return out


def holder_ids(blocked: dict[str, list[str]]) -> list[str]:
    return sorted({hid for ids in blocked.values() for hid in ids}, key=ticket_ids.sort_key)


def wait_text(blocked: dict[str, list[str]], cap: int) -> str:
    """`src/a.py (T-003 has it first)`: which file a ticket waits for, and who holds it."""
    parts = [f"{f} ({', '.join(ids)} {'has' if len(ids) == 1 else 'have'} it first)" for f, ids in blocked.items()]
    more = f", +{len(parts) - SHOWN_FILES} more" if len(parts) > SHOWN_FILES else ""
    return ", ".join(parts[:SHOWN_FILES]) + more + (f"; limit {cap} per file" if cap > 1 else "")


def clears_when(blocked: dict[str, list[str]], cap: int) -> str:
    ids = holder_ids(blocked)
    if len(ids) == 1:
        return f"when {ids[0]} merges"
    return f"when {', '.join(ids)} merge" if cap <= 1 else f"when enough of {', '.join(ids)} merge"


def planning_credit(cfg, tickets: list) -> int:
    """How many `planned` tickets wait for a file and so do not use up a `limits.plan_ahead` slot: koi can plan work on
    other files meanwhile. At most `billing.max_parallel`, so a busy file never gets the whole backlog planned."""
    ready = [t for t in tickets if t.status == "planned" and t.touches and not t.meta.get("branch")]
    held = holders(cfg, tickets) if ready else []
    if not held:
        return 0
    most, n = max(0, int(cfg.billing.max_parallel)), 0
    for t in ready:
        if n >= most:
            break
        n += bool(blockers(t.id, effective_touches(cfg.repo, t), held, int(cfg.limits.max_same_file), tickets))
    return n
