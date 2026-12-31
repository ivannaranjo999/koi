"""Language versions the agent image lacks: the IMAGE row of `koi get todo` (describe, take off)."""
from __future__ import annotations

import sys

from koi import cli, image_need, textfmt
from koi.commands import todo_texts


def run(args) -> int:
    cfg = cli._cfg(args)
    item = next(iter(image_need.items(cfg)), None)
    if item is None or (args.action_id or item["id"]).lower() != item["id"]:
        print(f"koi: no missing language versions {args.action_id or ''}".rstrip() + f" on {image_need.TICKET}", file=sys.stderr)
        return 1
    if args.action == "show":
        print(textfmt.kv([("Ticket", image_need.TICKET), ("Action", item["id"]), ("What", item["what"]),
                          ("Why", item["why"]), ("How", item["how"]), ("Image", cfg.runner.image)]))
        return 0
    if args.action == "dismiss":
        image_need.dismiss(cfg)
        print(f"{image_need.DISMISSED}.")
        return 0
    return todo_texts.nothing_to_approve(image_need.TICKET, item["id"], f"to see the image and decide: {item['how']}")
