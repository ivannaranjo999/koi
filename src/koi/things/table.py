"""The verb table: every thing `koi` knows and what each verb does to it.

The parser and its help (`parse`), `koi -h`, what works inside kAI's container (`kai/inside.py`) and what kAI may run
without a question (`kai/permissions.py`) all come from here. A new thing is one `Thing` in a group module of `GROUPS`.

The rule of `READ_VERBS`: a `get` or a `describe` never changes koi's state, never asks a question that changes
something and never prints a secret, whatever arguments follow. kAI runs them without asking because of it.
tests/test_things.py runs the examples of every such entry to check it, so each entry needs at least one.

`get` is the short view, `describe` the same thing in full. A thing has `describe` only if you can pick one from a
list by name or id, so every `describe` takes a name; a report (usage, cost, a release) has `get` with options.
"""
from __future__ import annotations

import argparse
import difflib
from dataclasses import dataclass, field
from importlib import import_module
from typing import Callable, Iterable

from koi import ticket_ids

# Every verb there is, in the order help shows them. A verb is a command as soon as one thing has it.
VERBS = {
    "get": "List things, or show one in short",
    "describe": "Everything about one thing",
    "create": "Make a new one",
    "set": "Change a value",
    "edit": "Change one in your editor",
    "delete": "Remove one",
    "run": "Start one now",
}
READ_VERBS = ("get", "describe")
LIST_VERB = "get"  # `koi get tickets`, but `koi describe ticket T-3`
GROUPS = ("koi.things.work", "koi.things.reports", "koi.things.setup", "koi.things.machine")  # modules with a tuple THINGS


@dataclass(frozen=True)
class Entry:
    """What one verb does to one thing."""

    help: str  # one line
    handler: str  # "module:function", imported when it runs, so other commands do not get slower
    examples: tuple[str, ...] = ()  # whole commands, for the help and the tests
    args: Callable[[argparse.ArgumentParser], None] = lambda s: None
    in_kai: bool = True  # works inside kAI's container
    instead: str = ""  # when it does not: what does the same there

    def run(self, args: argparse.Namespace) -> int:
        module, name = self.handler.split(":")
        return getattr(import_module(module), name)(args)


@dataclass(frozen=True)
class Thing:
    name: str
    plural: str  # the name again for a thing there is only one of
    help: str  # one line
    verbs: dict[str, Entry] = field(default_factory=dict)
    short: tuple[str, ...] = ()
    cannot: dict[str, str] = field(default_factory=dict)  # verb people try -> one line that says why not and what helps

    @property
    def words(self) -> tuple[str, ...]:
        """Everything a person may type for it."""
        return tuple(dict.fromkeys((self.name, self.plural, *self.short)))

    def word(self, verb: str) -> str:
        """The word help shows after this verb, and the parser knows."""
        return self.plural if verb == LIST_VERB else self.name


def things() -> tuple[Thing, ...]:
    return tuple(t for group in GROUPS for t in import_module(group).THINGS)


def verbs() -> list[str]:
    """The verbs at least one thing has."""
    known = things()
    return [v for v in VERBS if any(v in t.verbs for t in known)]


def with_verb(verb: str) -> list[Thing]:
    return [t for t in things() if verb in t.verbs]


def is_ticket_id(word: str) -> bool:
    """`T-3`, `t3` or `3`: a ticket id alone means that ticket."""
    return bool(ticket_ids.ID.fullmatch(ticket_ids.normalize_id(word)))


def find(word: str) -> Thing | None:
    """The thing a word names, or None."""
    name = "ticket" if is_ticket_id(word) else word
    return next((t for t in things() if name in t.words), None)


def nearest(word: str, known: Iterable[str]) -> str | None:
    """The known word a typo most likely means."""
    return next(iter(difflib.get_close_matches(word, list(known), 1, 0.7)), None)
