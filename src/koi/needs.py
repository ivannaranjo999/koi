"""What waits for a person: the one list behind `koi todo`, `koi status`, the digest, Telegram and the dashboard (T-499).

`items` gives every open item of a project with a short text and the exact command that deals with it. A new kind of
item is added here, never in one of the places that show the list, so their lists and counts cannot disagree.
Read only, no AI. A ticket in `needs_human` is always in the list: as a `hold` with the reason from its log, unless its
own open planner question or blocking action (which end the wait) are listed already.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import Any

from koi import data_requests, deploy_jobs, gates, human_actions, questions, remote_data_jobs, rule_proposals, times, tool_update
from koi import dropped
from koi.board import CLOSED, Board, BrokenTicketError, normalize_id
from koi.need_impact import Impact, Impacts
from koi.workflow import NEEDS_HUMAN

ASK_NOTHING = (*CLOSED, "paused")  # closed, or stopped by the person: their questions wait for nobody
NO_REASON = "needs a decision"  # e.g. a hand edit of the ticket file
BY_HAND = "you moved it to Needs you"
_ENTRY = re.compile(r"\s*-\s+(?:(\d{4}-\d\d-\d\d \d\d:\d\d)\s+)?(?:\S+:\s+)?needs human: (.*)")
_MOVED = re.compile(rf"\s*-\s+(?:(\d{{4}}-\d\d-\d\d \d\d:\d\d)\s+)?human: moved to {NEEDS_HUMAN}\s*$")
_NEXT = re.compile(r"\s*-\s+\d{4}-\d\d-\d\d \d\d:\d\d\s|## ")
_ASKED = re.compile(r"[\w-]+ has questions: (.*)", re.S)
_DECISION = re.compile(r"[\w-]+ needs a decision\b")


@dataclass(frozen=True)
class Need:
    kind: str  # gate | hold | dropped | question | action | deploy | tools | data | fetch | rule
    ticket: str  # ticket id, or DEPLOY, TOOLS, DATA, RULES
    id: str  # G1, Q1, A1, ..., the dropped ticket; "" for a hold, which is the ticket itself
    text: str  # one line; may carry a time token (`times.localize`)
    command: str  # what deals with it
    title: str = ""
    waits: bool = False  # the ticket goes no further without the person
    since: str = ""  # as stored: host local time, or ISO UTC for a gate
    chat: str = ""  # the same as a Telegram command, when there is one
    obj: Any = field(default=None, compare=False, repr=False)  # the ticket
    raw: dict = field(default_factory=dict, compare=False, repr=False)  # the gate, question or action
    impact: Impact = field(default=Impact(), compare=False)  # what it blocks; set by `ticket_items` and `items`

    def as_dict(self) -> dict:
        """For `koi todo --json`."""
        return {"kind": self.kind, "ticket": self.ticket, "id": self.id or None, "title": self.title,
                "text": times.localize(self.text), "command": self.command, "waits": self.waits,
                "blocks": self.impact.text, "blocks_tickets": [*self.impact.tickets, *self.impact.parents],
                "blocks_release": self.impact.release, "todo": todo(self),
                "since": self.since or None, "why": self.raw.get("why") or None, "how": self.raw.get("how") or None,
                "default": self.raw.get("default") or None}


def _line(text: Any) -> str:
    return " ".join(str(text or "").split())


# ---------------------------------------------------------------- holds: tickets in needs_human
def held(text: str) -> tuple[str | None, str]:
    """(reason, since) of the LAST time the log of a ticket says it was handed to a person; (None, "") without one."""
    reason, since, open_entry = None, "", False
    for line in text.splitlines():
        if m := _ENTRY.match(line):
            reason, since, open_entry = m.group(2), m.group(1) or "", True
        elif m := _MOVED.match(line):
            reason, since, open_entry = BY_HAND, m.group(1) or "", False
        elif open_entry and _NEXT.match(line):
            open_entry = False
        elif open_entry:  # a question of several lines
            reason += "\n" + line
    return (reason.strip() or None, since) if reason is not None else (None, "")


def question_text(reason: str) -> str:
    """What was asked in a reason `<role> has questions: a; b`, whole; "" for another reason."""
    m = _ASKED.match(reason)
    return m.group(1).strip() if m else ""


def gave_up(t, reason: str, max_attempts: int) -> bool:
    """A ticket that is held because its runs failed, not because somebody asks something."""
    return not question_text(reason) and int(t.meta.get("attempts") or 0) >= max_attempts and " failed " in reason


def asked(reason: str) -> list[str]:
    """The questions in a reason `<role> has questions: a; b`."""
    return [q.strip() for q in question_text(reason).split("; ") if q.strip()]


def wants_answer(reason: str) -> bool:
    """An agent asked something: a retry without a note would only make it ask again."""
    return reason == NO_REASON or bool(_ASKED.match(reason) or _DECISION.match(reason))


def _listed_otherwise(t, reason: str | None) -> bool:
    """The wait ends with an item that is listed itself, or it is answered and koi acts at its next tick."""
    waiting = questions.waiting(t)
    if waiting:
        return reason is None or reason.startswith("planner has questions")
    if any(q.get("kind") == "wait" and q.get("status") == "answered" and not q.get("handled")
           for q in questions.questions(t)):
        return True
    return t.meta.get("return_to") == "done" and bool(human_actions.blocking_open(t))


def hold_command(t, reason: str, cfg=None, store=None) -> str:
    """What a person runs to let the ticket go on. Where a plain retry would end in the same hold at once, the
    command also removes its cause."""
    retry = f"koi retry {t.id}"
    if t.meta.get("return_to") == "done":  # merged already: working on it again would be wrong
        return f"koi done {t.id}"
    if wants_answer(reason):
        return f'{retry} --note "your answer"'
    if cfg is not None and store is not None and reason.startswith("ticket budget of $"):
        cap = int(store.cost_for_ticket(t.id) + cfg.billing.per_ticket_usd) + 1
        return f"koi config set billing.per_ticket_usd {cap} && {retry}"
    if cfg is not None and "; resolver budget " in reason and cfg.limits.max_resolver_runs:
        return f"koi config set limits.max_resolver_runs {cfg.limits.max_resolver_runs + 1} && {retry}"
    if "its branch is missing" in reason:  # there is nothing to merge: build it again
        return f"{retry} --to in_progress"
    return retry


def chat_command(tid: str, command: str) -> str:
    """The Telegram form of a `hold_command`, "" when there is none."""
    return {f"koi retry {tid}": f"/retry {tid}", f"koi done {tid}": f"/done {tid}",
            f'koi retry {tid} --note "your answer"': f"/retry {tid} your answer"}.get(command, "")


def hold(t, cfg=None, store=None) -> Need | None:
    """The wait of a ticket in `needs_human`; None in any other status, or when `_listed_otherwise`."""
    if t.status != NEEDS_HUMAN:
        return None
    reason, since = held(t.text())
    if _listed_otherwise(t, reason):
        return None
    reason = reason or NO_REASON
    command = hold_command(t, reason, cfg, store)
    chat = chat_command(t.id, command)
    return Need("hold", t.id, "", _line(reason), command, t.title, True, since, chat, t, {"reason": reason})


# ---------------------------------------------------------------- the other kinds
def open_questions(t) -> list[dict]:
    """The planner questions of a ticket that are still worth an answer."""
    return [] if t.status in ASK_NOTHING else questions.open_questions(t)


def _question(t, q: dict) -> Need:
    waits = q.get("kind") == "wait" and t.status == NEEDS_HUMAN
    # without a text koi asks in the terminal: the way to answer yes or no
    command = f"koi todo answer {t.id} {q['id']}" + ("" if q.get("yes_no") else ' "your answer"')
    return Need("question", t.id, str(q["id"]), _line(q.get("text")), command, t.title, waits, str(q.get("asked") or ""),
                f"/retry {t.id} your answer" if waits else "", t, q)


def open_actions(t) -> list[dict]:
    """The human actions of a ticket still to do. A done ticket keeps them (set a key, publish); a dropped one not."""
    return [] if t.status == "dropped" else human_actions.open_actions(t)


def _action(t, a: dict) -> Need:
    return Need("action", t.id, str(a["id"]), _line(a.get("what")), f"koi todo done {t.id} {a['id']}", t.title,
                a.get("blocking") is True, obj=t, raw=a)


def _gate(t, g: dict) -> Need:
    return Need("gate", t.id, str(g["id"]), gates.wait_note(t), gates.commands(t, g)[0], t.title, True,
                str(g.get("asked_at") or ""), obj=t, raw=g)


def dropped_deps(cfg, tickets) -> list[Need]:
    """Open tickets that depend on, or name in `ships_with`, a dropped one: they would wait forever.

    Only the ticket that names the dropped one waits (`Engine.ship_state`); its partners go on."""
    board, status, out = Board.for_config(cfg), {t.id: t.status for t in tickets}, []
    for t in tickets:
        for dep in map(normalize_id, [*t.depends_on, *t.ships_with]):
            if dep not in status:  # the caller asked about some tickets only
                try:
                    status[dep] = board.get(dep).status
                except (KeyError, BrokenTicketError):
                    status[dep] = ""
        for dep in dropped.blockers(t, status):
            text = dropped.depends_text([dep])
            out.append(Need("dropped", t.id, dep, text, f"koi edit {t.id} --without {dep}", t.title, True, obj=t,
                            raw={"reason": text}))
    return out


def _system(kind: str, title: str, ticket: str, item: dict) -> Need:
    return Need(kind, ticket, str(item["id"]), _line(item.get("what")), _line(item.get("how")), title, raw=item)


def _rule(p: dict) -> Need:
    return Need("rule", rule_proposals.TICKET, p["id"], _line(p["what"]), rule_proposals.commands(p["id"])[0],
                "Proposed house rule", since=p["at"], raw=p)


_TODO = {"gate": "look at the result, then approve it or say what to change",
         "action": "do the step, then mark it done",
         "dropped": "go on without it, undrop it, or drop this ticket too",
         "deploy": "try the deploy again, or dismiss it",
         "tools": "read why it failed, then dismiss it",
         "data": "allow or skip the data",
         "fetch": "try the fetch again, or dismiss it",
         "rule": "accept or dismiss the rule"}


def todo(n: Need) -> str:
    """One line in plain words: what the person does about it."""
    if n.kind == "question":
        return "answer it, or take the default" if n.raw.get("default") else "answer it"
    if n.kind == "action" and n.raw.get("setting"):
        return "apply the setting, or change it yourself and mark this done"
    if n.kind != "hold":
        return _TODO[n.kind]
    if n.command.startswith("koi done "):
        return "mark it done: the work is merged"
    if n.command.startswith("koi config set "):
        return "raise the limit, then retry"
    if n.command.endswith("--to in_progress"):
        return "retry: the work is built again"
    if wants_answer(n.raw["reason"]):
        return "answer the agents"
    return "retry; add a note when something should change"


def impact_line(n: Need) -> str:
    """The sentence of every dashboard card: what the item blocks and what to do about it."""
    return f"{n.impact.text[0].upper()}{n.impact.text[1:]}. To do: {todo(n)}."


def _with_impact(cfg, store, tickets, found: list[Need]) -> list[Need]:
    impacts = Impacts(cfg, store, tickets)
    return [replace(n, impact=impacts.of(n)) for n in found]


def ticket_items(cfg, store, tickets) -> list[Need]:
    """What the tickets themselves wait for, by kind and then in board order."""
    out = [_gate(t, g) for t in tickets if (g := gates.open_gate(t))]
    out += [n for t in tickets if (n := hold(t, cfg, store))]
    out += dropped_deps(cfg, tickets)
    out += [_action(t, a) for t in tickets for a in open_actions(t)]
    out += [_question(t, q) for t in tickets for q in open_questions(t)]
    return _with_impact(cfg, store, tickets, out)


def items(cfg, store, tickets) -> list[Need]:
    """Everything that waits for the person in one project, what holds other work first, then what holds only its own ticket."""
    out = ticket_items(cfg, store, tickets)
    if cfg.deploy:
        out += [_system("deploy", "Failed deploy", deploy_jobs.TICKET, f) for f in deploy_jobs.failures(cfg, store)]
    out += [_system("tools", "Agent tools", tool_update.TICKET, f) for f in tool_update.failures(cfg)]
    out += [_system("data", "Data for agents", i["ticket"], i)
            for i in data_requests.items(cfg, data_requests.load(store))]
    out += [_system("fetch", "Failed data fetch", remote_data_jobs.TICKET, f)
            for f in remote_data_jobs.failures(cfg, store)]
    out += [_rule(p) for p in rule_proposals.todo_rows(cfg, store)]
    return sorted(out, key=lambda n: (n.impact.rank, not n.waits))
