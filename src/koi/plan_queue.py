"""Which fresh ideas may be planned now (just-in-time planning); re-exported by `ops.py`."""

from __future__ import annotations

from koi import arch_review


def plan_queue(tickets: list, planning_ids: set[str] | frozenset[str], plan_ahead: int,
               workflow=None, blocked: int = 0) -> tuple[list, list]:
    """Just-in-time planning: which fresh backlog tickets may go to the planner now, and which must wait.

    Planned-ahead = `planned` tickets without a branch (incl. split children) plus fresh backlog tickets
    being planned right now. Re-plans (`replans` > 0, a branch, or planner questions) are never limited or counted.
    `blocked` planned tickets wait for a file (`same_files.planning_credit`) and do not count as planned ahead.
    Fresh priority 1/2 tickets are always allowed, even when the queue is full.
    A workflow whose Ideas stage runs the builder (lean) plans and builds in one run: nothing waits.
    Returns (allowed, waiting), both ordered by (priority, number)."""
    status = {t.id: t.status for t in tickets}

    def fresh(t) -> bool:
        return (t.status == "backlog" and not arch_review.is_review(t)  # an architecture review plans nothing
                and not t.meta.get("branch") and not (t.meta.get("replans") or 0)
                and not t.meta.get("questions")  # planned before: back with the human's answers
                and all(status.get(d) == "done" for d in t.depends_on))

    ahead = sum(1 for t in tickets if (t.status == "planned" and not t.meta.get("branch"))
                or (fresh(t) and t.id in planning_ids))
    idle = sorted((t for t in tickets if fresh(t) and t.id not in planning_ids), key=lambda t: (t.priority, t.number))
    ideas = workflow.get("backlog") if workflow is not None else None
    if ideas is not None and ideas.roles[:1] == ["builder"]:
        return sorted(idle, key=lambda t: (t.priority, t.number)), []
    free = max(0, max(1, int(plan_ahead)) - max(0, ahead - max(0, blocked)))
    urgent = [t for t in idle[free:] if t.priority <= 2]  # p1/p2 ideas jump the queue
    return sorted(idle[:free] + urgent, key=lambda t: (t.priority, t.number)), [t for t in idle[free:] if t.priority > 2]
