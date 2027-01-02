"""A person changes a ticket's text after it was created: a note in the log, or a new description.

The description is what stands between the fields and the part koi keeps itself: the `## Log`, and a `## Investigation`
right before it. Only the description is ever replaced. The old one is kept in `<board>/old-texts/<id>/`."""
from __future__ import annotations

import datetime as dt
import re
from pathlib import Path

from koi import autoideas, dropped
from koi.board import CLOSED, Board, Ticket
from koi.store import Store

NOTE = "human note: "  # how a person's note starts in the log (`koi retry --note` writes the same)
REPLACEABLE = ("backlog", "planned")
_LOG = re.compile(r"^## Log[ \t]*$", re.M)
_SECTION = re.compile(r"^##(?!#)[ \t]*(.*?)[ \t]*$", re.M)
_ID_LINE = re.compile(r"^(?:idea|sweep)-id: .+$", re.M)  # what `autoideas.idea_ids` reads


def split(body: str) -> tuple[str, str]:
    """(description, koi's part) of a ticket body; either may be empty."""
    logs = list(_LOG.finditer(body))
    cut = logs[-1].start() if logs else len(body)
    sections = list(_SECTION.finditer(body, 0, cut))
    if sections and sections[-1].group(1) == "Investigation":
        cut = sections[-1].start()
    return body[:cut].strip("\n").rstrip(), body[cut:]


def description(t: Ticket) -> str:
    return split(t.body)[0]


def note_refusal(t: Ticket) -> str:
    """Why this ticket takes no note; "" when it does."""
    return f"{t.id} is {t.status}: a note is only for an open ticket" if t.status in CLOSED else ""


def add_note(store: Store, board: Board, tid: str, note: str) -> str:
    """One log line and nothing else; the answer says when an agent is at work and does not see it."""
    board.add_log(tid, NOTE + note)
    working = any(r["ticket_id"] == tid for r in store.active_runs())
    return f"{tid}: note added" + ("; the agent working on it now does not see it, the next run gets it" if working else "")


def replace_refusal(store: Store, board: Board, t: Ticket) -> str:
    """Why the description cannot be replaced; "" when it can."""
    if why := dropped.leave_refusal(t):
        return why
    if t.status not in REPLACEABLE:
        why = f"{t.id} is {t.status}: its text can only be replaced while it is backlog or planned"
    elif store.runs(t.id, 1) or t.meta.get("branch") or board.handoffs(t.id):
        why = f"an agent has already worked on {t.id}, so its text stays"
    else:
        return ""
    if t.status in CLOSED:
        return why
    return f'{why}; add a note instead: koi set {t.id} note="..."'


def _checked(old: str, new: str) -> str:
    """The new description as it will be stored; ValueError when it cannot be one."""
    new = new.replace("\r\n", "\n").strip("\n").rstrip()
    if not new.strip():
        raise ValueError("the new text is empty")
    if new == old:
        return new
    sections = _SECTION.findall(new)
    if _LOG.search(new) or sections[-1:] == ["Investigation"]:
        raise ValueError("the text must not have a '## Log' section, nor end with an '## Investigation' one: koi keeps "
                         "those itself")
    # the fingerprints of a ticket koi filed: without them it would file the same finding again
    lost = [m.group(0) for m in _ID_LINE.finditer(old) if not autoideas.idea_ids(m.group(0)) <= autoideas.idea_ids(new)]
    return new + "\n\n" + "\n".join(lost) if lost else new


def _keep(board: Board, tid: str, text: str) -> Path:
    folder = board.root / "old-texts" / tid
    folder.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    path, n = folder / f"{stamp}.md", 1
    while path.exists():
        n += 1
        path = folder / f"{stamp}-{n}.md"
    path.write_text(text + "\n", encoding="utf-8")
    return path


def replace(store: Store, board: Board, tid: str, new: str) -> str:
    """Put `new` in the place of the description; ValueError (nothing changed) when that is not allowed."""
    t = board.get(tid)
    if why := replace_refusal(store, board, t):
        raise ValueError(why)
    old, kept = split(t.body)
    new = _checked(old, new)
    if new == old:
        return f"{t.id}: the text is unchanged"
    saved = _keep(board, t.id, old)
    board.set_body(t.id, f"\n{new}\n\n{kept}", log=f"human: text replaced, the old text is in {saved}")
    return f"{t.id}: text replaced; the old one is in {saved}"
