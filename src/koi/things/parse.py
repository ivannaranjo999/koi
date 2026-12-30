"""`koi VERB THING [NAME]` on the command line: the parsers built from the table, and the words people type.

`rewrite` runs before argparse and leaves one spelling: `koi get -p shop t` becomes `koi get tickets -p shop`, `koi get 3`
becomes `koi get tickets 3`. It also answers a word that is no thing and a verb a thing does not have.
"""
from __future__ import annotations

import argparse
import sys
from typing import Callable, NoReturn

from koi.things import table


# ------------------------------------------------------------------ help
def things_help(verb: str) -> str:
    """`koi get` and `koi get -h`: the things this verb knows."""
    rows = [(", ".join(dict.fromkeys((t.word(verb), *t.words))), t.help) for t in table.with_verb(verb)]
    width = max(len(words) for words, _ in rows)
    lines = [f"Usage:  koi {verb} THING [NAME] [OPTIONS]", "", f"{table.VERBS[verb]}.", "", "Things:",
             *(f"  {words:<{width}}  {text}" for words, text in rows), ""]
    if verb != "create" and any(t.name == "ticket" for t in table.with_verb(verb)):
        lines.append(f"A ticket id alone is enough: koi {verb} T-3.")
    return "\n".join([*lines, f"Run 'koi {verb} THING -h' for its options."]) + "\n"


class _LeafHelp(argparse.HelpFormatter):
    """Keeps the lines of a text that has some, so no example breaks in the middle of a command."""

    def _fill_text(self, text, width, indent):
        return text if "\n" in text else super()._fill_text(text, width, indent)


class _ThingsHelp(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        print(things_help(self.const), end="")
        parser.exit()


def _list_things(args: argparse.Namespace) -> int:
    print(things_help(args.cmd), end="")
    return 0


# ------------------------------------------------------------------ parsers
def add_verbs(add: Callable[..., argparse.ArgumentParser], parser_class: type, subs: dict) -> None:
    """One command per verb with one subcommand per thing. `subs`: "get tickets" -> its parser, for usage errors."""
    for verb in table.verbs():
        s = add(verb, table.VERBS[verb].lower(), add_help=False)
        s.add_argument("-h", "--help", action=_ThingsHelp, nargs=0, const=verb, help=argparse.SUPPRESS)
        project_option(s)
        s.set_defaults(fn=_list_things, thing=None)
        sub = s.add_subparsers(dest="thing", metavar="THING", parser_class=parser_class, prog=f"koi {verb}")
        for thing in table.with_verb(verb):
            entry, word = thing.verbs[verb], thing.word(verb)
            others = [w for w in thing.words if w != word]
            also = f"Also: {', '.join(others)}\n\n" if others else ""
            leaf = sub.add_parser(word, description=entry.help, formatter_class=_LeafHelp,
                                  epilog=also + "\n  ".join(("Examples:", *entry.examples)))
            entry.args(leaf)
            project_option(leaf)
            leaf.set_defaults(fn=entry.run, thing=thing.name)
            subs[f"{verb} {word}"] = leaf


def project_option(s: argparse.ArgumentParser) -> None:
    s.add_argument("-p", "--project", metavar="NAME", default=argparse.SUPPRESS, help="the project (same as koi -p NAME)")


# ------------------------------------------------------------------ words
def _takes_value(*parsers: argparse.ArgumentParser) -> set[str]:
    return {o for p in parsers for a in p._actions if a.nargs != 0 for o in a.option_strings}


def _first_word(argv: list[str], start: int, takes: set[str]) -> int | None:
    """Where the first argument stands that is no option and no value of one."""
    i = start
    while i < len(argv):
        if argv[i] == "--":
            return None
        if not argv[i].startswith("-"):
            return i
        i += 2 if argv[i] in takes else 1
    return None


def _options_first(words: list[str], takes: set[str]) -> list[str]:
    """`T-3 -p shop priority=1` as `-p shop T-3 priority=1`: argparse (before Python 3.12) gives up on arguments that stand on
    both sides of an option."""
    options, names, i = [], [], 0
    while i < len(words) and words[i] != "--":
        word = words[i]
        if not word.startswith("-") or word == "-" or word[1:2].isdigit():
            names.append(word)
        else:
            options.append(word)
            # argparse also takes the start of a long option for it
            if i + 1 < len(words) and (word in takes or word.startswith("--") and "=" not in word and any(o.startswith(word) for o in takes)):
                i += 1
                options.append(words[i])
        i += 1
    return [*options, *names, *words[i:]]


def _refuse(text: str) -> NoReturn:
    print(f"koi: {text}", file=sys.stderr)
    raise SystemExit(2)


def rewrite(argv: list[str], parser: argparse.ArgumentParser, subs: dict) -> list[str]:
    """argv with the word after a verb as the table writes it, right after the verb. Other commands stay as they are."""
    at = _first_word(argv, 0, _takes_value(parser))
    if at is None or argv[at] not in table.verbs():
        return argv
    verb = argv[at]
    where = _first_word(argv, at + 1, _takes_value(*(p for name, p in subs.items() if name.startswith(f"{verb} "))))
    if where is None:
        return argv
    word = argv[where]
    thing = table.find(word)
    if thing is None:
        guess = table.nearest(word, [w for t in table.with_verb(verb) for w in t.words])
        _refuse(f"no thing called '{word}'" + (f", did you mean: koi {verb} {guess}" if guess else "")
                + f" (koi {verb} lists the things)")
    if verb not in thing.verbs:
        if verb in thing.cannot:
            _refuse(thing.cannot[verb])
        _refuse(f"'{verb}' does not work for {'' if thing.plural == thing.name else 'a '}{thing.name}; use: "
                + ", ".join(f"koi {v} {thing.word(v)}" for v in table.VERBS if v in thing.verbs))
    name = [word] if table.is_ticket_id(word) else []
    if name and verb == "create":  # else the id would become the title of a new ticket
        _refuse(f'a new ticket gets its id from koi; use: koi create {thing.word(verb)} "TITLE"')
    rest = [*argv[at + 1:where], *name, *argv[where + 1:]]
    return [*argv[:at + 1], thing.word(verb), *_options_first(rest, _takes_value(subs[f"{verb} {thing.word(verb)}"]))]
