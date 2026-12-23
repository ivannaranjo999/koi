"""`koi todo` for a failed update of the agent tools: the TOOLS row (show, done)."""
from __future__ import annotations

import sys

from koi import cli, textfmt, tool_update, tool_versions


def rows(cfg) -> list:
    return tool_update.todo_rows(cfg)


def handles(args) -> bool:
    return args.action not in ("list", "answer") and (args.id or "").upper() == tool_update.TICKET


def run(args) -> int:
    cfg = cli._cfg(args)
    item = next(iter(tool_update.failures(cfg)), None)
    if item is None or (args.action_id or item["id"]).lower() != item["id"]:
        print(f"koi: no failed tool update {args.action_id or ''}".rstrip() + f" on {tool_update.TICKET}", file=sys.stderr)
        return 1
    if args.action == "show":
        rec = tool_update.last(cfg.runner.image)
        print(textfmt.kv([("Ticket", tool_update.TICKET), ("Action", item["id"]), ("What", item["what"]),
                          ("Why", item["why"]), ("How", item["how"]), ("Image", cfg.runner.image),
                          ("Tried", tool_versions.text(rec.get("versions") or {})), ("When", textfmt.when(rec["at"]))]))
        return 0
    if args.action == "resolve":
        tool_update.dismiss(cfg)
        print("dismissed; the image was not changed.")
        return 0
    print(f"koi: nothing to apply; to try again: {item['how']}", file=sys.stderr)
    return 1
