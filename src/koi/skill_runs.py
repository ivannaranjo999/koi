"""Which skills a run got and which it really opened, read from its transcript (no AI). Bookkeeping only: an error here
becomes an event and never stops or fails a run."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable

from koi import feed

_WILD = r"\*"


def opened(actions: Iterable[feed.Action], names: Iterable[str]) -> set[str]:
    """The skills of `names` a tool call read a file of. Listing the folder does not count, nor does a failed read."""
    calls = [a.raw[0] for a in actions if a.raw and (a.shell or not a.error)]
    out = set()
    for name in names:
        folder = rf"ctx/skills/(?:{re.escape(name)}|{_WILD})"
        inside = re.compile(rf"{folder}/[\w.*-]")
        entered = re.compile(rf"{folder}(?![\w-]).*SKILL\.md", re.S)  # cd ctx/skills/x && cat SKILL.md
        if any(inside.search(c) or entered.search(c) for c in calls):
            out.add(name)
    return out


def started(store, run_id: int, ticket_id: str, names: list[str]) -> None:
    try:
        if names:
            store.add_skill_runs(run_id, names)
    except Exception as e:  # noqa: BLE001
        store.event("skills_error", f"run {run_id}: {e}", ticket_id)


def ended(store, run, workdir: Path) -> None:
    """Save what the run opened. Without a transcript it stays unknown."""
    try:
        names = store.skills_of_run(run["id"])
        if not names:
            return
        got = feed.read(workdir / "out" / "stream.jsonl", running=False)
        if got.actions:
            store.set_skills_opened(run["id"], opened(got.actions, names))
    except Exception as e:  # noqa: BLE001
        store.event("skills_error", f"run {run['id']}: {e}", run["ticket_id"])
