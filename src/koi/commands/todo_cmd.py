"""`koi todo`: what waits for a person. Routes approval gates, planner questions and DATA rows to their modules,
and lists all of them with the human actions."""
from __future__ import annotations

import sys

from koi import cli, human_actions, ops, prompt, textfmt
from koi.board import Board
from koi.commands import answers_cmd, data_todo, deploy_todo, gate_todo, tools_todo


def cmd_actions(args) -> int:
    is_answer = answers_cmd.handles(args)  # first: it rejects answer-only extras on other verbs
    if gate_todo.handles(args):
        return gate_todo.run(args)
    if is_answer:
        return answers_cmd.run(args)
    if deploy_todo.handles(args):  # a failed deploy: the DEPLOY pseudo ticket
        return deploy_todo.run(args)
    if tools_todo.handles(args):  # a failed tool update: the TOOLS pseudo ticket
        return tools_todo.run(args)
    if data_todo.handles(args):
        return data_todo.run(args)
    cfg = cli._cfg(args)
    board = Board.for_config(cfg)
    if args.action in ("resolve", "apply"):
        apply = args.action == "apply"
        if not args.id or not args.action_id:
            cli._missing(args.cmd, "ticket, action id")
        try:
            if apply:
                t = board.get(args.id)
                a = next((x for x in human_actions.actions(t) if str(x["id"]).upper() == args.action_id.upper()), None)
                if a is None:
                    raise KeyError(f"no action {args.action_id!r} on {t.id}")
                scope, value = human_actions.check_setting(a)
                st = a["setting"]
                where = scope + (f" {st['name']}" if st.get("name") else "")
                if not args.yes and not prompt.confirm(f"Set {st['key']} = {value!r} ({where}) and resolve {a['id']}?", False):
                    print("nothing changed")
                    return 1
            print(ops.resolve_human_action(board, args.id, args.action_id, apply=apply))
        except KeyError as e:
            print(f"koi: {e.args[0]}", file=sys.stderr)
            return 1
        except ValueError as e:
            print(f"koi: {e}; nothing changed", file=sys.stderr)
            return 1
        return 0
    gated = gate_todo.show_open(cfg, board, args)  # first: they hold work
    rows = ops.open_human_actions(board) + deploy_todo.rows(cfg) + tools_todo.rows(cfg) + data_todo.rows(cfg)
    if not rows:
        return answers_cmd.show_open(board, args, after_actions=gated)
    if gated and not getattr(args, "verbose", False):
        print()
    if getattr(args, "verbose", False):
        for t, a in rows:
            print(textfmt.kv([("Ticket", t.id), ("Action", a["id"]), ("Blocking", "yes" if a.get("blocking") else "no"),
                              ("What", a.get("what") or "-"), ("Why", a.get("why")), ("How", a.get("how"))]) + "\n")
    else:
        print(textfmt.table(["TICKET", "ACTION", "BLOCKING", "WHAT"],
                            [(t.id, a["id"], "yes" if a.get("blocking") else "no", a.get("what", ""))
                             for t, a in rows], flex=3))
    print("\nDetails: koi todo -v. Done: koi todo done TICKET ACTION.", file=sys.stderr)
    return answers_cmd.show_open(board, args, after_actions=True)
