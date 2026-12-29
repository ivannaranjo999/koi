"""House rules agents propose: the RULES rows of `koi get todo` (describe, apply = accept, done = dismiss)."""
from __future__ import annotations

import sys

from koi import cli, prompt, rule_proposals, textfmt


def handles(args) -> bool:
    return args.action not in ("list", "answer") and (args.id or "").upper() == rule_proposals.TICKET


def run(args) -> int:
    if not args.action_id:
        cli._missing(args.cmd, "rule name")
    cfg = cli._cfg(args)
    store = cli._stores(cfg)[0]
    try:
        p = rule_proposals.find(store, args.action_id)
        if args.action == "show":
            accept, dismiss = rule_proposals.commands(p["id"])
            print(textfmt.kv([("Ticket", rule_proposals.TICKET), ("Rule", p["id"]), ("Text", p["text"]),
                              ("Why", p["why"] or None), ("Asked by", f"{p['role']} on {p['ticket']}"),
                              ("When", textfmt.when(p["at"])), ("Accept", accept), ("Dismiss", dismiss)]))
        elif args.action == "apply":
            if not args.yes:
                print(f"{p['id']}: {p['text']}")
                if not prompt.confirm("Make this a house rule that every agent follows?", False):
                    print("nothing changed")
                    return 1
            rule_proposals.accept(cfg, store, p["id"])
            print(f"added the house rule {p['id']}; it applies to the next agent runs")
        else:
            rule_proposals.dismiss(store, p["id"])
            print(f"dismissed {p['id']}; no rule was added and koi will not ask for it again")
        return 0
    except KeyError as e:
        print(f"koi: {e.args[0]}", file=sys.stderr)
    except (ValueError, OSError) as e:
        print(f"koi: {e}; nothing changed", file=sys.stderr)
    return 1
