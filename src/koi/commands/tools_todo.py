"""A failed update of the agent tools: the TOOLS row of `koi get todo` (describe, take off)."""
from __future__ import annotations

import sys

from koi import cli, textfmt, tool_update, tool_versions
from koi.commands import todo_texts


def run(args) -> int:
    cfg = cli._cfg(args)
    item = next(iter(tool_update.failures(cfg)), None)
    if item is None or (args.action_id or item["id"]).lower() != item["id"]:
        print(f"koi: no failed tool update {args.action_id or ''}".rstrip() + f" on {tool_update.TICKET}", file=sys.stderr)
        return 1
    if args.action == "show":
        image = tool_update.shared_image(cfg)
        rec = tool_update.last(image)
        print(textfmt.kv([("Ticket", tool_update.TICKET), ("Action", item["id"]), ("What", item["what"]),
                          ("Why", item["why"]), ("How", item["how"]), ("Image", image),
                          ("Tried", tool_versions.text(rec.get("versions") or {})), ("When", textfmt.when(rec["at"]))]))
        return 0
    if args.action == "dismiss":
        tool_update.dismiss(cfg)
        print("dismissed; the image was not changed.")
        return 0
    return todo_texts.nothing_to_approve(tool_update.TICKET, item["id"], f"to try again: {item['how']}")
