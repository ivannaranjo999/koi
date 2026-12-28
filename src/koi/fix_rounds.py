"""Fix rounds with only small review findings: they run once on the medium tier. No AI, reads only the store and the ticket.

The reviewer names the kind of each finding (`finding_kinds` in result.json), `_bounce` records them on the ticket
(`fix_round`), and `ModelsMixin._model_plan` asks `applies` before it gives such a round the strongest model."""

from __future__ import annotations

from koi import escalation
from koi.board import Ticket
from koi.engine_parts.common import BUILD_ROLES, INFRA_OUTCOMES

# kind in result.json -> its words in the reason; every other kind (`code`) needs the normal model
SMALL = {"docs": "docs", "changelog": "changelog", "house_rule": "house rules", "missing_test": "missing tests"}


def small_kinds(result: dict) -> list[str]:
    """The kinds of a review that found only small things, else []. Without `finding_kinds` (older reviewer prompts of
    one's own) `blocking_kind: docs` counts as docs; a list that is empty, malformed or names anything else is not small."""
    if "finding_kinds" not in result:
        return ["docs"] if result.get("blocking_kind") == "docs" else []
    kinds = result["finding_kinds"]
    if not isinstance(kinds, list) or not all(isinstance(k, str) and k in SMALL for k in kinds):
        return []
    return [k for k in SMALL if k in kinds]


def record(run: int | None, kinds: list[str]) -> dict | None:
    """The `fix_round` of a ticket; None clears it."""
    return {"run": run, "kinds": list(kinds)} if run and kinds else None


def is_small(reason: str | None) -> bool:
    """Was a run with this `model_reason` the cheap round?"""
    return str(reason or "").startswith(escalation.SMALL_FIX)


def worked(store, tid: str) -> list:
    """The build runs of a ticket that did real work, over all its plans."""
    return [r for r in store.runs(tid, limit=500) if r["role"] in BUILD_ROLES and r["outcome"] not in INFRA_OUTCOMES]


def applies(store, t: Ticket, role: str, floor: int | None) -> dict | None:
    """The ticket's `fix_round` when its next run of `role` may use the medium tier. Not for sensitive work, a stage with
    a kept floor, a failed or continued run, once a build run worked after the review, after an earlier cheap round,
    or on a ticket whose build already tried a cheaper model (`explore:`): it was sent back, so the normal model takes over."""
    fix = t.meta.get("fix_round")
    if role not in BUILD_ROLES or not isinstance(fix, dict) or not isinstance(fix.get("run"), int):
        return None
    if not small_kinds({"finding_kinds": fix.get("kinds")}):
        return None
    if t.meta.get("risk") == "sensitive" or floor is not None or t.meta.get("attempts") or t.meta.get("continuations"):
        return None
    replan = escalation.last_replan(store, t.id)
    if any(r["id"] > fix["run"] or (is_small(r["model_reason"]) and r["started_at"] > replan)
           or str(r["model_reason"] or "").startswith(escalation.EXPLORE) for r in worked(store, t.id)):
        return None
    return fix


def reason(fix: dict, medium: str, normal: str) -> str:
    """`small fix: sonnet instead of opus, the review found only docs and changelog (run 12)`."""
    words = [SMALL[k] for k in fix["kinds"]]
    found = " and ".join(x for x in (", ".join(words[:-1]), words[-1]) if x)
    return f"{escalation.SMALL_FIX} {medium} instead of {normal}, the review found only {found} (run {fix['run']})"
