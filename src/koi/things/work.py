"""The things of the daily work: tickets and the agent runs that work on them."""
from __future__ import annotations

import argparse

from koi.things import output
from koi.things.table import Entry, Thing


def _get_tickets(s: argparse.ArgumentParser) -> None:
    s.add_argument("id", nargs="?", metavar="TICKET", help="only this one, as a short card (the filters are for the list)")
    s.add_argument("-a", "--all", action="store_true", help="include done and dropped tickets")
    s.add_argument("-s", "--status", action="append", metavar="STATUS",
                   help="only this status (repeat or comma-separate: -s testing,review)")
    s.add_argument("-P", "--priority", action="append", metavar="N", help="only this priority (repeat or comma-separate)")
    s.add_argument("--bug", action="store_true", help="only bugs")
    s.add_argument("--parent", metavar="ID", help="only the parts of this split ticket")
    s.add_argument("--queue", action="store_true", help="the queue view: running now, next up, and waiting by reason")
    s.add_argument("--description", action="store_true",
                   help="with TICKET: only its text, to change and give back to koi set TICKET --from -")
    output.add_option(s)


def _describe_ticket(s: argparse.ArgumentParser) -> None:
    s.add_argument("id", nargs="?", metavar="TICKET", help="ticket (a list to pick from is shown when missing)")
    s.add_argument("-n", "--limit", type=int, default=10, metavar="N", help="how many decisions (default 10)")


def _get_runs(s: argparse.ArgumentParser) -> None:
    s.add_argument("ticket", nargs="?", metavar="TICKET", help="only the runs of this ticket")
    s.add_argument("-n", "--limit", type=int, default=15, metavar="N", help="how many (default 15)")
    output.add_option(s)


def idea_args(s: argparse.ArgumentParser) -> None:
    """The arguments of `koi idea` and `koi create ticket`."""
    s.add_argument("text", nargs="*", help="the idea (asked for when missing, in a terminal)")
    s.add_argument("--details", help="more text for the builder")
    s.add_argument("--details-file", dest="body_file", metavar="FILE", help="read the ticket body from FILE")
    s.add_argument("-P", "--priority", type=int, default=3, help="1 (most urgent) to 5; default 3")
    s.add_argument("--bug", action="store_true", help="a bug: released on its own as a hotfix when done")
    s.add_argument("--ready", action="store_true", help="already planned: it is built, never split")
    s.add_argument("--role", default="auto", help="--ready: who builds it (default: koi decides)")
    s.add_argument("--depends", metavar="IDS", help="comma-separated ticket ids it must wait for")
    s.add_argument("--hotfix", action="store_true",
                   help="hotfix lane: branch from the release branch, merge there and release a patch")


def _set_ticket(s: argparse.ArgumentParser) -> None:
    from koi.commands.ticket_set import KEYS, STATUS_HELP

    s.add_argument("id", nargs="?", metavar="TICKET", help="ticket (a list to pick from is shown when missing)")
    s.add_argument("pairs", nargs="*", metavar="KEY=VALUE",
                   help="; ".join(f"{k}: {v}" for k, v in KEYS.items()) + f". Statuses: {', '.join(STATUS_HELP)}. "
                        "Without a pair, in a terminal, koi asks for the status")
    s.add_argument("--from", dest="from_file", metavar="FILE",
                   help="replace the ticket's description with this file (- = standard input); only in backlog and "
                        "planned, before an agent worked on it. The log and the fields stay")


def _edit_ticket(s: argparse.ArgumentParser) -> None:
    s.add_argument("id", nargs="?", metavar="TICKET", help="ticket (a list to pick from is shown when missing)")


def _delete_ticket(s: argparse.ArgumentParser) -> None:
    s.add_argument("id", nargs="?", metavar="TICKET", help="ticket (a list to pick from is shown when missing)")
    s.add_argument("-r", "--reason", help="why it will not be done (asked for in a terminal)")
    s.add_argument("--parts", action=argparse.BooleanOptionalAction, default=None,
                   help="a split ticket: also drop its open parts, or keep them (asked for in a terminal)")
    s.add_argument("--dry-run", action="store_true", help="only say what would be dropped")


THINGS = (
    Thing("ticket", "tickets", "Ideas and bugs the team works on", short=("t",), verbs={
        "get": Entry("Open tickets, the ones closest to done first; with TICKET its short card: where it is, why it "
                     "waits and what to do.", "koi.commands.get_cmd:get_tickets", args=_get_tickets,
                     examples=("koi get T-3 --description", "koi get tickets --bug", "koi get tickets -s backlog -P 1", "koi get tickets --parent T-3",
                               "koi get tickets --queue", "koi get tickets -a -o id", "koi get T-3")),
        "describe": Entry("Why a ticket waits, in full, then everything about it: its text, decisions, runs, times, "
                          "handoff and proof.", "koi.commands.get_cmd:describe_ticket", args=_describe_ticket,
                          examples=("koi describe ticket T-3", "koi describe T-3 -n 20")),
        "create": Entry("Give the team an idea or a bug; the builder takes it from there. The same as koi idea.",
                        "koi.commands.tickets:cmd_idea", args=idea_args,
                        examples=('koi create ticket "Dark mode" -P 2', 'koi create ticket "Login fails on Safari" --bug')),
        "set": Entry("Change its priority, kind, title, status, what it waits for, add a note, or replace its text. All pairs "
                     "are checked first: one wrong pair changes nothing.", "koi.commands.ticket_set:set_ticket", args=_set_ticket,
                     examples=("koi set T-3 priority=1 kind=bug", 'koi set ticket T-3 title="Shorter title"',
                               "koi set T-3 status=done", "koi set T-3 without=T-1", 'koi set T-3 note="also on phones"',
                               "koi set T-3 --from new-text.md")),
        "edit": Entry("Open its description in $VISUAL/$EDITOR; the rules are those of koi set TICKET --from.",
                      "koi.commands.ticket_edit:edit_ticket", args=_edit_ticket, in_kai=False,
                      instead='koi set TICKET --from -, or koi set TICKET note="..."', examples=("koi edit ticket T-3",
                                                                                              "koi edit T-3")),
        "delete": Entry("Say that a ticket will not be done: its agent stops and the board shows it in Done as dropped. Nothing "
                        "is lost: it keeps its log and runs, its branch becomes the git tag dropped/T-3, and koi set T-3 "
                        "status=backlog puts it back in Ideas.", "koi.commands.drop_cmd:delete_ticket", args=_delete_ticket,
                        examples=('koi delete ticket T-3 -r "nobody needs it"', "koi delete T-3 --dry-run")),
    }),
    Thing("run", "runs", "What agents did, one row per run", verbs={
        "get": Entry("Recent runs, newest first.", "koi.commands.get_cmd:get_runs", args=_get_runs,
                     examples=("koi get runs", "koi get runs T-3 -n 5", "koi get runs -o json")),
    }),
)
