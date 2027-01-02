"""Operator commands shared by the CLI and the dashboard.

The actions live here; the texts and the brain steps are in `ops_status.py`, `ops_cost.py` and `ops_brain.py`.

Every function returns plain text and never prints. Unknown ticket ids raise KeyError
(from `Board.get`); callers turn that into a message.
"""

from __future__ import annotations


from koi import dropped, human_actions
from koi import pause_check, tool_hold
from koi import workflow as workflow_mod
from koi import sent_back, ticket_text, yours_first
from koi.ops_brain import apply_brain
from koi.board import HUMAN_STATUS, Board, Ticket
from koi.engine_parts.common import building_status
from koi.store import Store

# ticket fields of a new start (re-plan, retry, undrop): the counters and the small fix round belong to the work before it
NEW_START = {"attempts": 0, "bounces": 0, "docs_bounces": 0, "conflicts": 0, "infra_failures": 0, "fix_round": None}
# a person's retry or undrop also forgets where a paused ticket would go back to
PERSON_RESTART = {**NEW_START, "return_to": None}

PRIORITIES = {1: "urgent", 2: "high", 3: "normal", 4: "low", 5: "someday"}


def create_goal(board: Board, text: str, details: str | None = None, priority: int = 3, kind: str = "feature",
                requested_by: str | None = None) -> str:
    title = text.strip()
    body = f"## Goal\n{title}\n"
    if details:
        body += f"\n## Details\n{details}\n"
    t = board.create(title, body, status="backlog", priority=priority, kind=kind,
                     **({"requested_by": requested_by} if requested_by else {}))
    if t.kind == "bug":
        return f"{t.id} created as a bug; the builder picks it up next"
    return f"{t.id} created; the builder picks it up next"


def retry(board: Board, tid: str, note: str | None = None, to: str | None = None, workflow=None) -> str:
    from koi.engine import active_statuses  # lazy: engine imports ops
    from koi.engine_parts.common import ACTIVE_STATUSES

    active = active_statuses(workflow) if workflow is not None else ACTIVE_STATUSES

    t = dropped.movable(board.get(tid))
    target = to or t.meta.get("return_to") or "planned"
    if target not in active:
        target = "in_progress" if t.meta.get("branch") else "planned"
    how = sent_back.ANSWERED if note and t.status == "needs_human" else sent_back.RETRIED
    # a stage the person named (`--to`) is where the ticket goes and shows
    back = {} if to else sent_back.mark(t, target, how, workflow or workflow_mod.default_workflow())
    if note:
        board.update(t.id, log=ticket_text.NOTE + note)
    board.update(t.id, status=target, **PERSON_RESTART, **back, log=f"human: retry from {target}")
    return sent_back.message(t.id, how) if back else f"{t.id} moved to {target}"


def set_status(board: Board, tid: str, status: str, note: str, undrop: bool = False, **extra) -> str:  # extra: more fields
    t = board.get(tid) if undrop else dropped.movable(board.get(tid))
    extra = {"return_to": t.origin, **extra} if status == "paused" else extra
    board.update(t.id, status=status, log=f"human: {note}", **extra, **{HUMAN_STATUS: status})
    return f"{t.id} moved to {status}"


def set_priority(board: Board, tid: str, priority: int) -> str:
    t = board.get(tid)
    raised = {}  # koi's own ticket that a person raised no longer waits for the person's tickets (`yours_first.py`)
    if priority < t.priority:
        raised = {yours_first.RAISED: True}
    elif priority > t.priority and t.meta.get(yours_first.RAISED):
        raised = {yours_first.RAISED: False}
    board.update(t.id, priority=priority, log=f"human: priority -> {priority}", **raised)
    return f"{t.id} priority {priority} ({PRIORITIES.get(priority, '')})"


def set_kind(board: Board, tid: str, kind: str) -> str:
    t = board.get(tid)
    board.update(t.id, kind=kind, log=f"human: kind -> {kind}")
    return f"{t.id} marked as {kind}"


def mark_done(cfg, store: Store, board: Board, tid: str, note: str) -> str:
    """A human says the ticket is done (merged by hand): set the status and update the brain."""
    t = dropped.movable(board.get(tid))
    if t.status != "done":
        # Brain first: the coordinator's settle only looks at done/dropped tickets, so it cannot
        # reach this folder (and apply it stale-safe) between the two steps.
        apply_brain(cfg, store, t)
    return set_status(board, t.id, "done", note)


def resolve_human_action(board: Board, tid: str, action_id: str, apply: bool = False) -> str:
    """Mark an action done. Resolving the last blocking one lets a ticket held back from `done` finish.
    `apply=True` (explicit human calls only) first writes the action's `setting`; ValueError leaves it open."""
    t = board.get(tid)
    acts = human_actions.apply(t, action_id) if apply else human_actions.resolve(t, action_id)
    changes: dict = {"human_actions": acts}
    msg = f"{t.id}: action {action_id.upper()} " + ("applied and resolved" if apply else "resolved")
    t2 = Ticket(t.path, {**t.meta, "human_actions": acts}, t.body)
    if t.status == "needs_human" and t.meta.get("return_to") == "done" and not human_actions.blocking_open(t2):
        changes.update(status="done", return_to=None)
        msg += "; no blocking actions left, the ticket is done"
    board.update(t.id, log=f"human action {action_id.upper()} resolved", **changes)
    return msg


def pause(store: Store, board: Board, tid: str | None = None) -> str:
    if tid:
        return set_status(board, tid, "paused", "paused")
    store.set("paused", "1")
    return "koi paused: no new runs start (running ones finish). `koi resume` to continue."


def _resumed_stage(t: Ticket, wf, roles: list[str]) -> dict:
    """The status changes that take a paused ticket back. Its coding run may still work (`roles`: those of its active
    runs), when the person resumes before the coordinator stopped it: then the ticket is in Building, as when that run
    started from Ideas."""
    target = t.meta.get("return_to") or "planned"
    before = Ticket(t.path, {**t.meta, "status": target}, t.body)
    for role in roles:
        if building := building_status(before, role, wf):
            return {"status": building, "started_from": target}
    return {"status": target}


def resume(store: Store, board: Board, tid: str | None = None, force: bool = False, workflow=None) -> str:
    if tid:
        t = dropped.movable(board.get(tid))
        wf = workflow or workflow_mod.default_workflow()
        roles = [r["role"] for r in store.active_runs() if r["ticket_id"] == t.id]  # an agent still works: no wait
        changes = _resumed_stage(t, wf, roles)
        back = {} if roles else sent_back.mark(t, changes["status"], sent_back.RESUMED, wf)
        board.update(t.id, return_to=None, log="human: resumed", **changes, **back)
        return sent_back.message(t.id, sent_back.RESUMED) if back else f"{t.id} resumed"
    store.set("paused", None)
    if force:
        store.set("paused_until", None)
        store.set("pause_info", None)
        store.set(pause_check.ASK, "1")  # the numbers koi knows may be old: ask Claude for the real ones
        tool_hold.clear(store)
    return "koi resumed"


def smoke_probe() -> dict[str, str]:
    """Read-only check that this code can load every project on this machine: name -> "ok" or the error.

    Used by the supervisor before it restarts on new code (`koi smoke`). Loads each project's config and
    reads its board; never opens the database, migrates or creates a file or folder."""
    from koi import config as config_mod

    out: dict[str, str] = {}
    for name in config_mod.projects():
        try:
            cfg = config_mod.load(name)
            if not cfg.board_dir.is_dir():
                raise FileNotFoundError(f"board folder missing: {cfg.board_dir}")
            Board.for_config(cfg).tickets()
            out[name] = "ok"
        except Exception as e:  # report every project, not only the first broken one
            out[name] = f"{type(e).__name__}: {e}"[:300]
    return out


def workflow_removal(name: str, old_wf, wf_new, move_to: str | None, flag: str = "move_to") -> tuple[list[str], list]:
    """(removed stage ids, tickets to move) when a project's workflow changes from old_wf to wf_new.

    Raises ValueError (nothing changed) when tickets sit in a removed stage and `move_to` is not a surviving
    stage, or when the engine is running one of them. `flag` only names the option in the messages.
    """
    from koi import paths, workflow as w

    removed = w.removed_stages(old_wf, wf_new)
    if not removed:
        return [], []
    board = Board(paths.board_dir(name), stages=wf_new.ids)
    occupied = [t for t in board.tickets() if t.status in removed or t.meta.get("return_to") in removed]
    if not occupied:
        return removed, []
    where = ", ".join(f"{t.id} ({t.status})" if t.status in removed else f"{t.id} (paused, back to {t.meta.get('return_to')})"
                      for t in occupied)
    if not move_to:
        raise ValueError(f"stage(s) {', '.join(removed)} would be removed while tickets are in them: {where}\n"
                         f"nothing was changed. Name a stage that stays with {flag} to move them.")
    if move_to not in wf_new.ids:
        raise ValueError(f"{move_to!r} is not a stage of the new workflow ({', '.join(wf_new.ids)}); nothing was changed")
    busy = {r["ticket_id"] for r in Store(paths.project_db(name)).active_runs()}
    running = [t.id for t in occupied if t.id in busy]
    if running:
        raise ValueError(f"the engine is running {', '.join(running)} in a stage that would be removed; "
                         "wait for the run to end, then try again. Nothing was changed.")
    return removed, occupied


def workflow_move(name: str, wf_new, removed: list[str], moving: list, move_to: str) -> list[str]:
    """Move the tickets found by workflow_removal to `move_to` (one log line each); returns their ids."""
    from koi import paths

    board = Board(paths.board_dir(name), stages=wf_new.ids)
    for t in moving:
        changes = {}
        gone = t.status if t.status in removed else t.meta.get("return_to")
        if t.status in removed:
            changes["status"] = move_to
        if t.meta.get("return_to") in removed:
            changes["return_to"] = move_to
        board.update(t.id, log=f"workflow change: {gone} removed, moved to {move_to}", **changes)
    return [t.id for t in moving]
