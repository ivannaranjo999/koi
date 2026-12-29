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
    output.add_option(s)


def _describe_ticket(s: argparse.ArgumentParser) -> None:
    s.add_argument("id", nargs="?", metavar="TICKET", help="ticket (a list to pick from is shown when missing)")
    s.add_argument("-n", "--limit", type=int, default=10, metavar="N", help="how many decisions (default 10)")


def _get_runs(s: argparse.ArgumentParser) -> None:
    s.add_argument("ticket", nargs="?", metavar="TICKET", help="only the runs of this ticket")
    s.add_argument("-n", "--limit", type=int, default=15, metavar="N", help="how many (default 15)")
    output.add_option(s)


THINGS = (
    Thing("ticket", "tickets", "Ideas and bugs the team works on, and what each one waits for", short=("t",), verbs={
        "get": Entry("Open tickets, the ones closest to done first; with TICKET its short card: where it is, why it "
                     "waits and what to do.", "koi.commands.get_cmd:get_tickets", args=_get_tickets,
                     examples=("koi get tickets --bug", "koi get tickets -s backlog -P 1", "koi get tickets --parent T-3",
                               "koi get tickets --queue", "koi get tickets -a -o id", "koi get T-3")),
        "describe": Entry("Why a ticket waits, in full, then everything about it: its text, decisions, runs, times, "
                          "handoff and proof.", "koi.commands.get_cmd:describe_ticket", args=_describe_ticket,
                          examples=("koi describe ticket T-3", "koi describe T-3 -n 20")),
    }),
    Thing("run", "runs", "What agents did: one row per run (koi logs RUN shows one)", verbs={
        "get": Entry("Recent runs, newest first.", "koi.commands.get_cmd:get_runs", args=_get_runs,
                     examples=("koi get runs", "koi get runs T-3 -n 5", "koi get runs -o json")),
    }),
)
