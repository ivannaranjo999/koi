"""`koi todo` for the DATA rows (which data agents may use), and `koi todo show` for any row."""
from __future__ import annotations

import sys
from types import SimpleNamespace

from koi import cli, data_requests, human_actions, prompt, textfmt
from koi.board import Board
from koi.commands.data_init import picked


def rows(cfg) -> list[tuple[SimpleNamespace, dict]]:
    """The open DATA items, shaped like `ops.open_human_actions`: (ticket, action)."""
    store, _ = cli._stores(cfg)
    return [(SimpleNamespace(id=i["ticket"]), i) for i in data_requests.items(cfg, data_requests.load(store))]


def handles(args) -> bool:
    return args.action == "show" or (args.action != "list" and (args.id or "").upper() == data_requests.TICKET)


def _show(ticket_id: str, a: dict) -> None:
    print(textfmt.kv([("Ticket", ticket_id), ("Action", a["id"]), ("What", a.get("what") or "-"),
                      ("Why", a.get("why")), ("How", a.get("how"))]))
    if a.get("paths"):
        print("\n" + _paths(a))


def _paths(item: dict) -> str:
    return textfmt.table(["#", "PATH", "SIZE", "SOURCE"],
                         [(n, p["path"], textfmt.size_text(p["size"]), p["source"])
                          for n, p in enumerate(item["paths"], 1)])


def _find(cfg, ticket_id: str, action_id: str) -> tuple[str, dict]:
    if ticket_id.upper() == data_requests.TICKET:
        tid, found = data_requests.TICKET, [a for _, a in rows(cfg)]
    else:
        t = Board.for_config(cfg).get(ticket_id)
        tid, found = t.id, human_actions.actions(t)
    for a in found:
        if str(a["id"]).upper() == action_id.upper():
            return tid, a
    raise KeyError(f"no action {action_id!r} on {tid}")


def _apply(cfg, store, item: dict, args) -> int:
    chosen = [p["path"] for p in item["paths"]]
    only = getattr(args, "only", None)
    if only is not None:
        keep = picked(only, len(chosen)) if only.strip() else None
        if keep is None:
            raise ValueError(f"--only takes numbers from 1 to {len(chosen)} such as 1,3, or none")
        chosen = [chosen[i] for i in keep]
    if not args.yes:
        print(_paths(item))
        question = f"Let agents use {', '.join(chosen)}?" if chosen else "Save that agents get no data?"
        if not prompt.confirm(question, False):
            print("nothing changed")
            return 1
    data_requests.allow(cfg, store, item["id"], chosen)
    print(f"Agents may use {', '.join(chosen)} from their next run (runner.mounts of {cfg.name})."
          if chosen else f"Saved: no data from {item['id']}.")
    return 0


def run(args) -> int:
    if not args.id or not args.action_id:
        cli._missing(args.cmd, "ticket, action id")
    cfg = cli._cfg(args)
    try:
        tid, item = _find(cfg, args.id, args.action_id)
        if args.action == "show":
            _show(tid, item)
            return 0
        store, _ = cli._stores(cfg)
        if args.action == "apply":
            return _apply(cfg, store, item, args)
        data_requests.skip(cfg, store, item["id"])
        print(f"{item['id']} skipped; koi will not ask for {', '.join(p['path'] for p in item['paths'])} again.")
        return 0
    except KeyError as e:
        print(f"koi: {e.args[0]}", file=sys.stderr)
    except ValueError as e:
        print(f"koi: {e}; nothing changed", file=sys.stderr)
    return 1
