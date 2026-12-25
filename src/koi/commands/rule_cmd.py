"""Command handler: koi rule (the project's house rules)."""
from __future__ import annotations

import sys

from koi import cli, house_rules, textfmt


def rules_table(cfg) -> str:
    """The rules as a table ("" when there are none); lines of the file that were skipped are named on stderr."""
    rules, problems = house_rules.load(cfg)
    for p in problems:
        print(f"koi: house rules: {p}", file=sys.stderr)
    return textfmt.table(["NAME", "RULE"], rules, right=[]) if rules else ""


def cmd_rule(args) -> int:
    if args.action != "list":
        if not args.name:
            cli._missing("rule", "NAME")
        if args.action != "remove" and not args.text:
            cli._missing("rule", "TEXT")
    if (args.action == "list" and args.name) or (args.action == "remove" and args.text):
        print(f"koi: too many arguments for `koi rule {'ls' if args.action == 'list' else 'rm NAME'}`", file=sys.stderr)
        return 2
    cfg = cli._cfg(args)
    if args.action == "list":
        print(rules_table(cfg) or "no house rules yet (add one: koi rule add NAME TEXT)")
        return 0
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
