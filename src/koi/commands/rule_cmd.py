"""Command handlers: koi rule and koi get rules (the project's house rules)."""
from __future__ import annotations

import sys

from koi import cli, house_rules, textfmt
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
        return textfmt.empty("no house rules yet (add one: koi rule add NAME TEXT)")
    print(_table(rules))
    return 0


def cmd_rule(args) -> int:
    if not args.name:
        cli._missing("rule", "NAME")
    if args.action != "remove" and not args.text:
        cli._missing("rule", "TEXT")
    if args.action == "remove" and args.text:
        print("koi: too many arguments for `koi rule rm NAME`", file=sys.stderr)
        return 2
    cfg = cli._cfg(args)
    try:
        if args.action == "add":
            house_rules.add(cfg, args.name, " ".join(args.text))
        elif args.action == "edit":
            house_rules.edit(cfg, args.name, " ".join(args.text))
        else:
            house_rules.remove(cfg, args.name)
    except (ValueError, OSError) as e:
        print(f"koi: {e}", file=sys.stderr)
        return 1
    done = {"add": "added", "edit": "changed", "remove": "removed"}[args.action]
    print(f"{done} the house rule {args.name}; it applies to the next agent runs")
    return 0
