"""The weekly architecture review: when it is due, why it is skipped, its ticket, and the one cleanup ticket it gives.

Pure functions, no engine import. The review is a normal ticket with the front matter `review: architecture`; while it is
in the first stage the role `architect` runs it. `engine_parts/architecture.py` files it and acts on the result."""
from __future__ import annotations

import datetime as dt
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from koi.board import Ticket, normalize_kind, parse
from koi.workflow import END, Stage, Workflow

NAME = "architecture_review"  # the routine, the config section and the event kind
ROLE = "architect"
MARK = "architecture"  # front matter `review:`
TITLE = "Weekly architecture review"
EVERY_HOURS = 168
SINCE_KEY = "arch_review_since"  # when koi first could have run it: the first review is a week later
SHA_KEY = "arch_review_sha"  # the last commit a finished review looked at
ASKED_KEY = "arch_review_asked"  # "1": asked for where the repository cannot be read (dashboard container)
MAX_TOUCHES = 15  # hot files whose skeleton the run gets
CLOSED = ("done", "dropped", "split")
CLEANUP_TITLE = "Clean up what the architecture review found"


@dataclass
class ArchitectureReviewConfig:
    enabled: bool = True  # once a week one strong-model run reviews the whole code and files at most one cleanup ticket


def due(last: dt.datetime | None, since: dt.datetime, now: dt.datetime) -> bool:
    """A week after the last review (or skip), or after `since` when there was none."""
    return now - (last or since) >= dt.timedelta(hours=EVERY_HOURS)


def is_review(t: Ticket) -> bool:
    return t.meta.get("review") == MARK


def first_stage(wf: Workflow) -> Stage:
    """The first stage koi works on by itself: where the review ticket waits for the architect."""
    return next((s for s in wf.stages if s.id != END and (s.kind == "agent" or (s.kind == "automatic" and not s.roles))),
                wf.stages[0])


def stage_for(t: Ticket, wf: Workflow) -> Stage | None:
    """The stage of a review ticket in the first stage: the architect's own, with none of that stage's model, tools,
    turn limit, skills or MCP servers (they are meant for its roles). None for every other ticket."""
    if not is_review(t):
        return None
    first = first_stage(wf)
    if t.status != first.id:
        return None
    return Stage(id=first.id, title=first.title, kind="agent", roles=[ROLE], on_pass=first.on_pass, on_fail=first.on_fail,
                 tool=None if first.tool == "command" else first.tool)


def skip_reason(tickets: Sequence[Ticket], changed: bool) -> str | None:
    """Why no review is filed now, or None. One at a time: a review, or what came out of one, must be closed first."""
    ours = {t.id for t in tickets if is_review(t)}
    while more := {t.id for t in tickets if t.id not in ours and str(t.meta.get("parent") or "") in ours}:
        ours |= more  # the cleanup ticket, and the parts it may be split into
    for t in tickets:
        if t.id in ours and t.status not in CLOSED:
            return f"{t.id} “{t.title}” of the last review is still open"
    return None if changed else "no code file changed since the last review"


def body() -> str:
    return ("## Goal\nLook at the whole code once for what single tickets do not see: the same thing built in two places, "
            "patterns that differ without a reason, a rule applied in one path but not in its twin, and files that keep "
            "growing. File at most one cleanup ticket. Finding nothing is a good result.\n\n"
            "koi filed this ticket (`koi describe job architecture_review`). `architecture_review.enabled: false` turns it "
            "off.\n")


def _priority(meta: dict) -> tuple[str, int]:
    """(kind, priority): a cleanup is a chore; only duplication that hides a real bug, with the reason, is a bug."""
    reason = str(meta.get("priority_reason") or "").strip()
    return ("bug", 2) if normalize_kind(meta.get("kind")) == "bug" and reason else ("chore", 3)


def _touches(meta: dict) -> list[str]:
    raw = meta.get("touches") or []
    return [str(x).strip() for x in (raw if isinstance(raw, list) else [raw]) if str(x).strip()]


def cleanup(files: Sequence[Path]) -> tuple[dict, str, int] | None:
    """(front matter, body, number of files folded in) of the one cleanup ticket; None without a ticket file.

    More files than one become further findings of the first: a review never files several tickets."""
    texts = [text for f in sorted(files) if (text := f.read_text()).strip()]
    if not texts:
        return None
    (meta, main), *others = [parse(text) for text in texts]
    kind, priority = _priority(meta)
    keep = ("title", "role", "complexity", "risk", "brain_areas", "no_proof")
    out = {k: meta[k] for k in keep if meta.get(k)}
    out = {"title": CLEANUP_TITLE, **out, "kind": kind, "priority": priority}
    touches = [p for m in (meta, *(m for m, _ in others)) for p in _touches(m)]
    if touches:
        out["touches"] = list(dict.fromkeys(touches))
    for m, text in others:
        head = "" if "## Further findings" in main else "\n\n## Further findings"
        deeper = re.sub(r"^(#{1,4} )", r"##\1", text.strip(), flags=re.M)
        main = f"{main.rstrip()}{head}\n\n### {m.get('title') or 'More'}\n\n{deeper}\n"
    if kind == "bug":
        main = f"{main.rstrip()}\n\nPriority {priority}: {' '.join(str(meta['priority_reason']).split())}\n"
    return out, main, len(others)
