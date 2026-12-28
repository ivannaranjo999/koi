"""`koi todo` for failing tests on the git host: the TESTS row (show, done)."""
from __future__ import annotations

import sys

from koi import ci_results, cli, textfmt, times


def handles(args) -> bool:
    return args.action not in ("list", "answer") and (args.id or "").upper() == ci_results.TICKET


def run(args) -> int:
    store = cli._stores(cli._cfg(args))[0]
    item = ci_results.item(store)
    if item is None or (args.action_id or item["id"]).lower() != item["id"]:
        print(f"koi: no failing tests {args.action_id or ''}".rstrip() + f" on {ci_results.TICKET}", file=sys.stderr)
        return 1
    if args.action == "show":
        tests = ci_results.failed_tests(ci_results.load(store))
        print(textfmt.kv([("Ticket", ci_results.TICKET), ("Action", item["id"]), ("What", times.localize(item["what"])),
                          ("Why", item["why"]), ("Failed", tests or None), ("How", item["how"])]))
        return 0
    if args.action == "resolve":
        ci_results.dismiss(store)
        print("dismissed; koi says it again only when the tests passed and then fail anew.")
        return 0
    print("koi: nothing to apply; koi closes this when the tests pass again", file=sys.stderr)
    return 1
