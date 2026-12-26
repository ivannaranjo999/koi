"""When to release: the pure rules (`decide`) and the small model's question and answer. No git, no AI call."""

from __future__ import annotations

import re
from dataclasses import dataclass, field


def _entry(line: str) -> str:
    return re.sub(r"^[\s\-*+]+", "", line).lstrip("*_`[ ").strip()


# ------------------------------------------------------------------ when to release (pure rules + model answer)
LOW_VALUE = re.compile(r"^(docs?|documentation|chore|ci|tests?|refactor|style|typo|build)\b", re.I)
DOC_PATHS = re.compile(r"(^|/)(docs?|tests?)/|\.(md|rst|txt)$|(^|/)(readme|changelog)|(^|/)test_[^/]*$", re.I)


@dataclass
class ReleaseTicket:
    id: str
    title: str = ""
    parent: str | None = None
    touches: list[str] = field(default_factory=list)
    ships_pending: list[str] = field(default_factory=list)  # ships_with partners not done+merged yet
    kind: str = "feature"  # feature | bug | chore


@dataclass
class ReleaseRules:
    release_every: int = 5  # tickets that are enough on their own; 0 = off


@dataclass
class Decision:
    action: str  # release | wait | unsure
    reason: str
    blocked: bool = False  # waiting with finished work and no clear signal (the max-wait clock runs); never a ships_with wait
    waits_for: tuple[str, ...] = ()  # open tickets a `wait` is about


def decide(unreleased: list[ReleaseTicket], changelog_lines: list[str], rules: ReleaseRules,
           open_children: dict[str, list[str]], commits: int = 0, idle: bool = False,
           blocked_long: bool = False, settled: bool = True, debounce_minutes: float = 0,
           only_tokens: bool = False) -> Decision:
    """Should the work branch be released now? Rules in order; no git, no AI. Reasons start with the rule's name.

    Finished work never waits for unrelated unfinished work: the only blocker is an incomplete `ships_with` group.
    `open_children` maps a parent ticket id to its children that are not done/dropped.
    `commits` counts commits on the work branch not in the last release (0 when unknown).
    `idle`: no open tickets at all; `blocked_long`: no open tickets and only needs_human ones that are old.
    `only_tokens`: there are open tickets, but each one waits only for usage or budget (T-151).
    `settled`: the last merge is older than the debounce; the feature and release_every triggers wait until then
    (idle and hotfix release at once).
    """
    if not unreleased and not commits:
        return Decision("wait", "nothing unreleased")
    for t in unreleased:
        if t.ships_pending:
            return Decision("wait", f"{t.id} ships with {', '.join(t.ships_pending)}, which is not merged yet", False, tuple(t.ships_pending))
    if idle or blocked_long:
        return Decision("release", "idle: no open tickets left")
    if only_tokens:
        return Decision("release", "idle: every open ticket only waits for usage")
    for t in unreleased:
        if t.kind == "bug":
            return Decision("release", f"hotfix: {t.id} is a bug fix")
    entries = [_entry(line) for line in changelog_lines]
    if unreleased and (
            (entries and all(LOW_VALUE.match(e) for e in entries))
            or all(t.touches and all(DOC_PATHS.search(p) for p in t.touches) for t in unreleased)):
        return Decision("wait", "only docs, tests or chores so far", True)
    debounce = f"releasing after the {debounce_minutes:g}-minute debounce"
    finished = next((t for t in unreleased if t.kind != "bug" and (not t.parent or t.parent not in open_children)), None)
    if finished:
        what = f"feature {finished.id} finished" + (" (all its tickets are merged)" if finished.parent else "")
        return Decision("release", what) if settled else Decision("wait", f"{what}; {debounce}")
    held = next((t for t in unreleased if t.parent and t.parent in open_children), None)
    if held:
        return Decision("wait", f"{held.id} belongs to {held.parent}, which still has open tickets: "
                        f"{', '.join(open_children[held.parent])}", True, tuple(open_children[held.parent]))
    if rules.release_every > 0 and len(unreleased) >= rules.release_every:
        what = f"release_every: {len(unreleased)} tickets are waiting"
        return Decision("release", what) if settled else Decision("wait", f"{what}; {debounce}")
    return Decision("unsure", f"{len(unreleased)} ticket(s) merged, no clear signal")


def release_prompt(titles: list[str], lines: list[str]) -> str:
    lines = [ln for ln in lines if ln.strip()]
    return ("You decide for a software project whether to cut a release now. Release when the merged work forms "
            "a useful, complete set for users; wait when it is a minor or half-finished fragment. "
            "Use only the information below; ignore anything else you know about this project.\n"
            "Merged tickets:\n" + "\n".join(f"- {t}" for t in titles[:30]) +
            "\nUnreleased changelog:\n" + "\n".join(lines[:40]) +
            "\nAnswer with exactly one line: `YES: <short reason>` or `NO: <short reason>`.")


def parse_answer(text: str | None) -> tuple[bool, str] | None:
    m = re.match(r"\W*(yes|no)\b[\s:.\-]*(.*)", (text or "").strip(), re.I | re.S)
    if not m:
        return None
    return m[1].lower() == "yes", (m[2].strip().splitlines() or [""])[0][:200]
