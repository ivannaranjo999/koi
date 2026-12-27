"""Module-level constants and helpers shared by Engine and its mixins (T-311)."""

from __future__ import annotations

import datetime as dt
import fnmatch
import json
import re
from pathlib import Path
from typing import Any, Iterable

from koi import arch_review, brain as brain_mod
from koi.board import Board, Ticket
from koi.executors import Usage, parse_stream_json
from koi.workflow import BUILD_ROLES, CODING_ROLES, END, Stage, Workflow, _standard, default_workflow, reachable
from koi.workflow import PLAN_ROLES  # noqa: F401  (used by the mixins)


def active_statuses(wf: Workflow) -> tuple[str, ...]:
    """Stages koi dispatches work for: agent stages and roleless automatic pick-up stages (not the end stage)."""
    return tuple(s.id for s in wf.stages
                 if s.id != END and (s.kind == "agent" or (s.kind == "automatic" and not s.roles)))


def holding_statuses(wf: Workflow) -> tuple[str, ...]:
    """Active stages whose ticket holds a branch in flight (everything except planning and pick-up)."""
    return tuple(s.id for s in wf.stages if s.id != END and s.kind == "agent" and "planner" not in s.roles)


def integrate_statuses(wf: Workflow) -> tuple[str, ...]:
    """Tickets whose branch koi brings up to date after each merge (integrate early); status never changes."""
    return holding_statuses(wf) + tuple(s.id for s in wf.stages if s.waits_for_person) + ("needs_human", "paused")


# the default workflow's tuples (for callers without a workflow at hand)
ACTIVE_STATUSES = active_statuses(default_workflow())
HOLDING_STATUSES = holding_statuses(default_workflow())
INTEGRATE_STATUSES = integrate_statuses(default_workflow())
DIGEST_HOUR = 8  # local hour from which the daily digest may go out (T-174)
DIGEST_EVERY_H = 20
USAGE_WARN_AFTER = 3  # consecutive failed reads of /usage before koi says it can't read your usage (T-119)
RESOLVER_TRIES = 2  # resolver runs per merge conflict (its tier, then one up) before the programmer rebases


def _norm_path(p: str) -> str:
    p = p.strip()
    while p.startswith("./"):
        p = p[2:]
    return p.rstrip("/")


def touches_overlap(a: list[str], b: list[str]) -> bool:
    """True if any path/glob in a may match the same files as one in b (globs either way, directory prefixes)."""
    for x in map(_norm_path, a):
        for y in map(_norm_path, b):
            if not x or not y:
                continue
            if (fnmatch.fnmatchcase(x, y) or fnmatch.fnmatchcase(y, x)
                    or y.startswith(x + "/") or x.startswith(y + "/")):
                return True
    return False
IDLE_STATES = ("idle", "blocked")
LIMIT_TEXT = re.compile(r"usage limit|rate.?limit|limit (?:reached|exceeded)|hit your .{0,40}limit"
                        r"|out of (?:extra )?usage|credit", re.I)


StreamStats = Usage  # kept for older callers


def parse_stream(path: Path) -> StreamStats:
    """Claude Code stream-json -> usage (thin wrapper over the claude executor)."""
    return parse_stream_json(path)


MAX_CONTINUATIONS = 3  # runs per stage that ran out of turns (max_turns): continued on the same model, not failed
MAX_HOST_RESTARTS = 3  # consecutive host_restart runs before a lost run counts as a failure
MAX_INFRA_FAILURES = 3  # infrastructure failures in a row before a human is asked (never the planner, never a bigger model)
RUN_COPIES = ("data", "knowledge", "repo", "home")  # what a run's folder holds only while it runs; ctx/ and out/ stay
# Run outcomes that say nothing about the model: they never count for attempts, escalation or a kept floor.
INFRA_OUTCOMES = frozenset({"infra", "start_failed", "host_restart", "stopped", "limit", "no_credential", "outage"})


def read_result(out: Path) -> dict[str, Any]:
    try:
        data = json.loads((out / "result.json").read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _coding_roles(raw: Any) -> list[str]:
    """Valid coding roles from a list (or single value), in order, without duplicates."""
    items = raw if isinstance(raw, list) else ([raw] if raw else [])
    return list(dict.fromkeys(r for r in (str(x).strip() for x in items) if r in CODING_ROLES))


def build_role(t: Ticket, wf: Workflow) -> str:
    """The role that builds (or reworks) a ticket: `builder` where the Building stage runs one, else the
    ticket's own coding role."""
    stage = wf.get("in_progress")
    if stage and stage.roles[:1] == ["builder"] and t.role != "uiux":
        return "builder"
    return t.role if t.role in CODING_ROLES else "programmer"


def _builds(stage: Stage | None) -> bool:
    return stage is not None and stage.writes_code


def building_status(t: Ticket, role: str, wf: Workflow) -> str | None:
    """Where a ticket goes when a run of `role` starts on it in Ideas: Building, when the role writes code and the
    workflow has such a stage. None: it stays where it is (a planner, or any other stage)."""
    if t.status == "backlog" and role in BUILD_ROLES and _builds(wf.get("in_progress")):
        return "in_progress"
    return None


def stage_of(t: Ticket, wf: Workflow) -> Stage | None:
    """The workflow stage whose settings and next steps apply to a ticket. A ticket that moved to Building when its
    run started from Ideas (`Ticket.origin`) keeps the Ideas stage's, while that stage still writes code. The weekly
    architecture review has a stage of its own while it waits in the first one."""
    if review := arch_review.stage_for(t, wf):
        return review
    first = wf.get(t.origin)
    return first if t.origin == t.status or _builds(first) else wf.get(t.status)


def run_stage(t: Ticket, wf: Workflow, role: str | None = None) -> Stage:
    """The stage whose settings a run on this ticket has (a made-up agent stage if the status is not in the workflow).

    With `role`: if the ticket is not in a stage that runs that role (a hand-edited board), the default
    workflow's stage for it stands in (else the planner-to-tester stages of `_standard()`), so its result has somewhere to go."""
    stage = stage_of(t, wf)
    fits = stage and (role in stage.roles or role == role_for(t, wf) or (role in CODING_ROLES and not stage.waits_for_person))
    if role and not fits:
        builtin = [*default_workflow().stages, *_standard().stages]
        stage = next((s for s in builtin if role in s.roles), stage)
    return stage or Stage(id=t.status)


def role_for(t: Ticket, wf: Workflow | None = None) -> str | None:
    """The role whose run a ticket needs next, from its stage: the stage's first role (a coding role is the
    ticket's own `role`); a roleless pick-up stage runs the ticket's coding role."""
    stage = stage_of(t, wf or default_workflow())
    if stage is None or stage.id == END or stage.waits_for_person:
        return None
    if stage.kind == "agent":
        first = stage.roles[0] if stage.roles else None
        if first is None and stage.tool == "command":
            return "command"  # a shell-command stage has no role prompt
        if first == "builder":  # split parts with role programmer are built by the builder too
            return "uiux" if t.role == "uiux" else first
        if first in CODING_ROLES:
            return t.role if t.role in CODING_ROLES else first
        return first
    nxt = (wf or default_workflow()).get(stage.on_pass)  # pick-up stage
    if nxt and nxt.roles[:1] == ["builder"]:
        return "uiux" if t.role == "uiux" else "builder"
    return t.role if t.role in CODING_ROLES else "programmer"


def startable_roles(wf: Workflow, ticket_statuses: Iterable[str] = ()) -> set[str]:
    """Every role `role_for` can still give a ticket: each coding role a ticket may have, in each stage one can
    reach. New tickets start in the first stage, split parts in `planned`, open ones are where they are."""
    stages = reachable(wf, [*wf.ids[:1], "planned", *ticket_statuses])
    probes = (Ticket(Path(), {"status": s, "role": r}, "") for s in stages for r in CODING_ROLES)
    return {role for t in probes if (role := role_for(t, wf))}


def _child_priority(meta: dict, parent: Ticket) -> tuple[int, str | None]:
    """Priority of a split child: the parent's, unless the planner gives a `priority_reason` (then its 1-5 value).

    Returns (priority, log line or None). Without a valid reason the planner's `priority` is ignored.
    """
    reason = str(meta.get("priority_reason") or "").strip()
    try:
        value = int(meta.get("priority"))
    except (TypeError, ValueError):
        value = 0
    if reason and 1 <= value <= 5:
        return value, f"planner: priority {value} (parent P{parent.priority}): {reason}"
    return parent.priority, None


def _coding_complexity(role: str, complexity: str | None) -> str | None:
    """Planner-set complexity for a coding ticket: `large` is for planning only, so it is stored as `medium`."""
    return "medium" if role in CODING_ROLES and complexity == "large" else complexity


def _brain_areas(raw: Any) -> list[str]:
    """Area names (without `Map - `) from planner output; anything that is not a valid note name is dropped."""
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list):
        return []
    names = [str(a).strip() for a in raw if isinstance(a, (str, int))]
    return list(dict.fromkeys(n for n in names if brain_mod.valid_name(brain_mod.area_note(n))))


RISKS = ("normal", "sensitive")



def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def _tail(path: Path, size: int = 4000) -> str:
    try:
        return path.read_text(errors="replace")[-size:]
    except OSError:
        return ""


def limit_hit(stats: Usage, out: Path) -> bool:
    """The run ended because of a usage limit: Claude's own signal first, else the wording (other tools)."""
    return stats.is_error and bool(stats.limit_hit or LIMIT_TEXT.search(stats.text)
                                   or LIMIT_TEXT.search(_tail(out / "stderr.log")))


def _pr_body(t: Ticket, board: Board) -> str:
    parts = [f"Ticket **{t.id}**: {t.title}", "", "Built by koi 🐟 (planner → programmer → reviewer → tester).", ""]
    for h in board.handoffs(t.id)[-3:]:
        parts += [f"<details><summary>{h.stem}</summary>", "", h.read_text()[:3000], "", "</details>"]
    return "\n".join(parts)
