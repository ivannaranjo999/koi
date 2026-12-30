"""Command handlers of the thing `rule` (the project's house rules): koi get, create, set, edit and delete rule."""
from __future__ import annotations

import sys
from typing import Callable

from koi import cli, house_rules, textfmt
from koi.commands import editor
from koi.things import output


def _load(cfg) -> list:
    """The rules; lines of the file that were skipped are named on stderr."""
    rules, problems = house_rules.load(cfg)
    for p in problems:
        print(f"koi: house rules: {p}", file=sys.stderr)
    return rules


def _table(rules: list) -> str:
    return textfmt.table(["NAME", "RULE"], rules, right=[]) if rules else ""


def rules_table(cfg) -> str:
    """The rules as a table ("" when there are none)."""
    return _table(_load(cfg))


def get_rules(args) -> int:
    rules = _load(cli._cfg(args))
    if args.name:
        rules = [r for r in rules if r.name == args.name]
        if not rules:
            print(f"koi: {house_rules.unknown(args.name)}", file=sys.stderr)
            return 1
    if args.output:
        rows = [{"name": r.name, "text": r.text} for r in rules]
        output.show(args.output, rows[0] if args.name else rows, ident=lambda r: r["name"])
        return 0
    if not rules:
        return textfmt.empty("no house rules yet (add one: koi create rule NAME TEXT)")
    print(_table(rules))
    return 0


def _change(done: str, name: str, change: Callable[[], None]) -> int:
    try:
        change()
    except (ValueError, OSError) as e:
        print(f"koi: {e}", file=sys.stderr)
        return 1
    print(_said(done, name))
    return 0


def _said(done: str, name: str) -> str:
    return f"{done} the house rule {name}; it applies to the next agent runs"


def create_rule(args) -> int:
    cfg = cli._cfg(args)
    return _change("added", args.name, lambda: house_rules.add(cfg, args.name, " ".join(args.text)))


def set_rule(args) -> int:
    cfg = cli._cfg(args)
    return _change("changed", args.name, lambda: house_rules.edit(cfg, args.name, " ".join(args.text)))


def delete_rule(args) -> int:
    cfg = cli._cfg(args)
    return _change("removed", args.name, lambda: house_rules.remove(cfg, args.name))


def edit_rule(args) -> int:
    """The text of one rule in the editor; lines are joined, because a rule is one line."""
    cfg = cli._cfg(args)
    rule = next((r for r in _load(cfg) if r.name == args.name), None)
    if rule is None:
        print(f"koi: {house_rules.unknown(args.name)}", file=sys.stderr)
        return 1

    def save(text: str) -> int:
        house_rules.edit(cfg, args.name, " ".join(text.split()))
        print(_said("changed", args.name))
        return 0

    return editor.edit_text(args, f"{args.name}.txt", rule.text + "\n", save)
