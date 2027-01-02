"""What waits for a person: the one list behind `koi get todo`, `koi status`, the digest and the dashboard.

`items` gives every open item of a project with a short text and the exact command that deals with it. A new kind of
item is added here, never in one of the places that show the list, so their lists and counts cannot disagree.
Read only, no AI. A ticket in `needs_human` is always in the list: as a `hold` with the reason from its log, unless its
own blocking action (which ends the wait) is listed already.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import Any

from koi import ci_results, data_requests, deploy_jobs, fixed_values, gates, human_actions, remote_data_jobs, rule_proposals, textfmt, times
from koi import dropped, image_need, pr_text, tool_approval, tool_requests, tool_update
from koi.board import Board, BrokenTicketError, normalize_id
from koi.need_impact import Impact, Impacts
from koi.workflow import NEEDS_HUMAN

NO_REASON = "needs a decision"  # e.g. a hand edit of the ticket file
BY_HAND = "you moved it to Needs you"
_ENTRY = re.compile(r"\s*-\s+(?:(\d{4}-\d\d-\d\d \d\d:\d\d)\s+)?(?:\S+:\s+)?needs human: (.*)")
_MOVED = re.compile(rf"\s*-\s+(?:(\d{{4}}-\d\d-\d\d \d\d:\d\d)\s+)?human: moved to {NEEDS_HUMAN}\s*$")
_NEXT = re.compile(r"\s*-\s+\d{4}-\d\d-\d\d \d\d:\d\d\s|## ")
_ASKED = re.compile(r"[\w-]+ has questions: (.*)", re.S)
_DECISION = re.compile(r"[\w-]+ needs a decision\b")


@dataclass(frozen=True)
class Need:
    kind: str  # gate | hold | dropped | action | deploy | tools | image | data | fetch | tests | rule | project_tools
    ticket: str  # ticket id, or DEPLOY, TOOLS, IMAGE, DATA, TESTS, RULES, PROJECT-TOOLS
    id: str  # G1, A1, ..., the dropped ticket; "" for a hold, which is the ticket itself
    text: str  # one line; may carry a time token (`times.localize`)
    command: str  # what deals with it
    title: str = ""
    waits: bool = False  # the ticket goes no further without the person
    since: str = ""  # as stored: host local time, or ISO UTC for a gate
    obj: Any = field(default=None, compare=False, repr=False)  # the ticket
    raw: dict = field(default_factory=dict, compare=False, repr=False)  # the gate or action
    impact: Impact = field(default=Impact(), compare=False)  # what it blocks; set by `ticket_items` and `items`

    def as_dict(self) -> dict:
        """For `koi get todo -o json`."""
        return {"kind": self.kind, "ticket": self.ticket, "id": self.id or None, "title": self.title,
                "text": times.localize(self.text), "command": self.command, "waits": self.waits,
                "blocks": self.impact.text, "blocks_tickets": [*self.impact.tickets, *self.impact.parents],
                "blocks_release": self.impact.release, "todo": todo(self),
                "since": self.since or None, "why": self.raw.get("why") or None, "how": self.raw.get("how") or None}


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


def gave_up(t, reason: str) -> bool:
    """A ticket that is held because its runs failed, not because somebody asks something."""
    return not question_text(reason) and int(t.meta.get("attempts") or 0) >= fixed_values.MAX_ATTEMPTS and " failed " in reason


def asked(reason: str) -> list[str]:
    """The questions in a reason `<role> has questions: a; b`."""
    return [q.strip() for q in question_text(reason).split("; ") if q.strip()]


def wants_answer(reason: str) -> bool:
    """An agent asked something: a retry without an answer would only make it ask again."""
    return reason == NO_REASON or bool(_ASKED.match(reason) or _DECISION.match(reason))


def answer_since(t) -> str:
    """Since when an agent's question holds the ticket (as in its log); "" when it waits for no answer."""
    if t.status != NEEDS_HUMAN:
        return ""
    reason, since = held(t.text())
    return since if reason and wants_answer(reason) else ""


def _listed_otherwise(t) -> bool:
    """The wait ends with an item that is listed itself."""
    return t.meta.get("return_to") == "done" and bool(human_actions.blocking_open(t))


def done_command(tid: str) -> str:
    """The command that marks a ticket done by hand."""
    return f"koi set {tid} status=done"


def answer_command(tid: str) -> str:
    """The command that answers what an agent asked."""
    return f'koi answer {tid} "your answer"'


def finishes(n: Need) -> bool:
    """Marking it done is what the person does: the work is merged."""
    return n.command == done_command(n.ticket)


def hold_command(t, reason: str, cfg=None, store=None) -> str:
    """What a person runs to let the ticket go on. Where a plain retry would end in the same hold at once, the
    command also removes its cause."""
    retry = f"koi retry {t.id}"
    if cfg is not None and (row := tool_approval.row_for(cfg, store, tool_requests.waits(t))):
        return f"koi describe todo {tool_approval.TICKET} {row['id']}"
    if t.meta.get("return_to") == "done":  # merged already: working on it again would be wrong
        return done_command(t.id)
    if pr_text.GONE in reason:  # most likely merged; the reason names the other ways
        return done_command(t.id)
    if wants_answer(reason):
        return answer_command(t.id)
    if cfg is not None and store is not None and reason.startswith("ticket budget of $"):
        cap = int(store.cost_for_ticket(t.id) + cfg.billing.per_ticket_usd) + 1
        return f"koi set config billing.per_ticket_usd {cap} && {retry}"
    # no resolver runs left: the builder rebases. A missing branch: there is nothing to merge, build it again
    if "; resolver budget " in reason or pr_text.MISSING in reason:
        return f"{retry} --to in_progress"
    return retry


def button_does_it(n: Need) -> bool:
    """A hold the dashboard's Retry, Answer or Done deals with: the command of `hold_command` adds nothing."""
    retry = f"koi retry {n.ticket}"
    return n.command in (retry, answer_command(n.ticket), done_command(n.ticket))


def hold(t, cfg=None, store=None) -> Need | None:
    """The wait of a ticket in `needs_human`; None in any other status, or when `_listed_otherwise`."""
    if t.status != NEEDS_HUMAN:
        return None
    reason, since = held(t.text())
    if _listed_otherwise(t):
        return None
    reason = reason or NO_REASON
    command = hold_command(t, reason, cfg, store)
    return Need("hold", t.id, "", _line(reason), command, t.title, True, since, t,
                {"reason": reason, "for_tools": bool(tool_requests.waits(t)), "tool_row": tool_approval.TICKET in command})


def in_tool_row(n: Need) -> bool:
    """A hold that is not listed itself: the row of the tool its ticket waits for stands for it."""
    return bool(n.raw.get("tool_row"))


# ---------------------------------------------------------------- the other kinds
def open_actions(t) -> list[dict]:
    """The human actions of a ticket still to do. A done ticket keeps them (set a key, publish); a dropped one not."""
    return [] if t.status == "dropped" else human_actions.open_actions(t)


def _action(t, a: dict) -> Need:
    return Need("action", t.id, str(a["id"]), _line(a.get("what")), human_actions.command(t.id, a), t.title,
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
            out.append(Need("dropped", t.id, dep, text, f"koi set {t.id} without={dep}", t.title, True, obj=t,
                            raw={"reason": text}))
    return out


def _system(kind: str, title: str, ticket: str, item: dict) -> Need:
    return Need(kind, ticket, str(item["id"]), _line(item.get("what")), _line(item.get("command") or item.get("how")), title, raw=item)


def _rule(p: dict) -> Need:
    return Need("rule", rule_proposals.TICKET, p["id"], _line(p["what"]), rule_proposals.commands(p["id"])[0],
                "Proposed house rule", since=p["at"], raw=p)


_TODO = {"gate": "look at the result, then approve it or say what to change",
         "action": "do the step, then mark it done",
         "dropped": "go on without it, put it back, or drop this ticket too",
         "deploy": "try the deploy again, or dismiss it",
         "tools": "read why it failed, then dismiss it",
         "image": "look at the image koi proposes, or dismiss it",
         "data": "allow or skip the data",
         "fetch": "try the fetch again, or dismiss it",
         "tests": "look at the failed run, or dismiss it",
         "rule": "accept or dismiss the rule"}


def todo(n: Need) -> str:
    """One line in plain words: what the person does about it."""
    if n.kind == "action" and n.raw.get("setting"):
        return "apply the setting, or change it yourself and mark this done"
    if n.kind == tool_approval.KIND:
        return tool_approval.TODO[n.raw["state"]]
    if n.kind != "hold":
        return _TODO[n.kind]
    if n.raw.get("for_tools"):
        return ("decide about the tool" if n.raw["tool_row"] else
                "nothing, koi goes on after the build; a retry goes on without the tool")
    if finishes(n):
        return "mark it done: the work is merged"
    if n.command.startswith("koi set config "):
        return "raise the limit, then retry"
    if n.command.endswith("--to in_progress"):
        return "retry: the work is built again"
    if wants_answer(n.raw["reason"]):
        return "answer the agents"
    return "retry; add a note when something should change"


def item_text(n: Need) -> str:
    """What one item is, in one line for a terminal."""
    return textfmt.plain(times.localize(n.text))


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
    return _with_impact(cfg, store, tickets, out)


def tool_items(cfg, store, tickets) -> list[Need]:
    """The rows about project tools; one that tickets wait for holds them."""
    found = _with_impact(cfg, store, tickets, [_system(tool_approval.KIND, "Project tools", tool_approval.TICKET, i)
                                               for i in tool_approval.items(cfg, store)])
    return [replace(n, waits=bool(n.impact.ticket)) for n in found]


def items(cfg, store, tickets) -> list[Need]:
    """Everything that waits for the person in one project, what holds other work first, then what holds only its own ticket."""
    out = [n for n in ticket_items(cfg, store, tickets) if not in_tool_row(n)]
    if cfg.deploy:
        out += [_system("deploy", "Failed deploy", deploy_jobs.TICKET, f) for f in deploy_jobs.failures(cfg, store)]
    out += [_system("tools", "Agent tools", tool_update.TICKET, f) for f in tool_update.failures(cfg)]
    out += [_system("image", "Language versions", image_need.TICKET, i) for i in image_need.items(cfg)]
    out += tool_items(cfg, store, tickets)
    out += [_system("data", "Data for agents", i["ticket"], i)
            for i in data_requests.items(cfg, data_requests.load(store))]
    out += [_system("fetch", "Failed data fetch", remote_data_jobs.TICKET, f)
            for f in remote_data_jobs.failures(cfg, store)]
    if tests := ci_results.item(store):
        out.append(replace(_system("tests", "Tests on the git host", ci_results.TICKET, tests),
                           command=f"koi describe todo {ci_results.TICKET} {ci_results.ITEM}"))
    out += [_rule(p) for p in rule_proposals.todo_rows(cfg, store)]
    return sorted(out, key=lambda n: (n.impact.rank, not n.waits))
