"""A ticket with work that goes back to wait for an agent: after an answer, a retry, a resume, a re-plan or a wait for a
project tool.

Its status stays the one it goes back to (Ideas, Ready), so the queue, the file limit, the usage rules and the next
run are as for any ticket there. Only what is shown differs: Building, with a short note. This module is the one
place that says when (`mark`), what is shown (`shown_status`) and in which words. Pure."""
from __future__ import annotations

from koi.board import Ticket
from koi.workflow import Workflow

MARK = "waits_again"  # ticket meta: how it came back; `Board.update` forgets it with the next status change
WORK = "work_saved"  # ticket meta: its branch has commits of its own (set where a run's work is saved)
BUILDING = "in_progress"

ANSWERED, RETRIED, RESUMED, REPLANNED, TOOLS = "answered", "retried", "resumed", "replanned", "tools"
_NOTES = {ANSWERED: "answered, waits for an agent", RETRIED: "sent back, waits for an agent",
          RESUMED: "resumed, waits for an agent", REPLANNED: "back with the builder, waits for an agent",
          TOOLS: "tool decided, waits for an agent"}
_BACK_TO = ("backlog", "planned", BUILDING)  # from these the builder goes on with the work
OWNER_ANSWERS = ("- Answer any open questions yourself as the product owner. Choose the simplest reasonable option and write the decision "
                 "down. Ask a human only for money, security, legal, privacy or irreversible or public actions (then set "
                 "\"human_only\": true in result.json).\n")  # for the builder, in the handoff of a ticket that had questions
KEPT = "the work so far is kept, the builder goes on with it"


def keeps_work(t: Ticket, target: str, wf: Workflow) -> bool:
    """Does a builder go on with this ticket's work when it goes back to `target`? False without work of its own, for a
    ticket that was through, and for a workflow without a Building stage."""
    stage = wf.get(BUILDING)
    return bool(t.meta.get(WORK) and t.meta.get("branch") and t.status != "done" and target in _BACK_TO
                and stage is not None and stage.writes_code)


def mark(t: Ticket, target: str, how: str, wf: Workflow) -> dict:
    """The fields to set beside `status=target` on a ticket that goes back."""
    return {MARK: how} if keeps_work(t, target, wf) else {}


def _marked(t: Ticket) -> str:
    how = str(t.meta.get(MARK) or "")
    return how if how in _NOTES and t.status in _BACK_TO else ""


def shown_status(t: Ticket) -> str:
    """The stage people see the ticket in."""
    return BUILDING if _marked(t) else t.status


def note(t: Ticket) -> str:
    """`answered, waits for an agent`, or "" for a ticket that did not come back with work."""
    return _NOTES.get(_marked(t), "")


def short_note(t: Ticket) -> str:
    """The first words of `note`, for a narrow table."""
    return note(t).split(",")[0]


def with_wait(t: Ticket, wait: str) -> str:
    """The note and the sentence on what the ticket waits for, as one text; either may be empty."""
    return "; ".join(filter(None, (note(t), wait)))


def message(tid: str, how: str) -> str:
    """What the person hears who sent the ticket back."""
    lead = {ANSWERED: f"{tid}: answer saved, ", RESUMED: f"{tid} resumed: "}.get(how, f"{tid}: ")
    return f"{lead}{KEPT}"
