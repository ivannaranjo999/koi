"""Project tools that wait for a yes, declared or asked for by an agent: the PROJECT-TOOLS rows of `koi get todo` (describe,
approve, take off)."""
from __future__ import annotations

import sys

from koi import cli, prompt, textfmt, tool_approval


_QUESTION = {"request": "Add this tool to the project and build it into the agents' image?",
             "request_local": "Did you install this tool on this machine?"}


def _show(row: dict) -> None:
    print(textfmt.kv([("Ticket", tool_approval.TICKET), ("Action", row["id"]), ("What", row["what"]), ("Why", row["why"]),
                      ("How", row["how"]), ("When", textfmt.when(row["at"]) if row.get("at") else None)]))
    print(f"\nThe steps:\n{row['steps']}")
    if row["output"]:
        print(f"\nThe end of the build log:\n{row['output']}")


def run(args) -> int:
    cfg = cli._cfg(args)
    store = cli._stores(cfg)[0]
    try:
        rows = [tool_approval.find(cfg, store, args.action_id)] if args.action_id else tool_approval.items(cfg, store)
        if not rows:
            raise KeyError(f"nothing waits for you on {tool_approval.TICKET}")
        if len(rows) > 1 and args.action != "show":
            raise KeyError(f"{tool_approval.TICKET} has {len(rows)} open items, say which one; nothing changed\n"
                           + "\n".join(f"  {r['id']}   {r['what']}" for r in rows))
        row = rows[0]
        if args.action == "show":
            for i, each in enumerate(rows):
                print("\n" if i else "", end="")
                _show(each)
        elif args.action == "dismiss":
            print(f"{tool_approval.dismiss(cfg, store, row['id'])}.")
        else:
            return _approve(cfg, store, row, args)
        return 0
    except KeyError as e:
        print(f"koi: {e.args[0]}", file=sys.stderr)
    except ValueError as e:
        print(f"koi: {e}; nothing changed", file=sys.stderr)
    return 1


def _approve(cfg, store, row: dict, args) -> int:
    if args.yes and not args.action_id:
        raise ValueError(f"--yes needs the id of the steps you read: koi describe todo {tool_approval.TICKET}")
    if row["can_build"] and not args.yes:
        asked = row["state"] in ("request", "request_local")  # its `why` has the warning
        print(f"{row['steps']}\n\n{row['why'] if asked else tool_approval.warning(cfg.project_tools)}")
        if not prompt.confirm(_QUESTION.get(row["state"], "Build these project tools into the agents' image of this project?"), False):
            print("nothing changed")
            return 1
    # Read again: the steps may have changed while the question was open
    said = tool_approval.approve(cli._cfg(args), store, row["id"])
    print(f"{said}." if said != tool_approval.BUILDS or cli._pid_alive() else "saved; koi is not running: it builds the image when koi starts (koi up).")
    return 0
