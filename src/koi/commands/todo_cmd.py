"""What waits for a person: `koi get todo` lists everything `koi.needs` finds (`todo_list`), `koi describe todo` shows one
item, `koi todo done|apply|answer` deals with it. The rows of a pseudo ticket (DATA, DEPLOY, ...) go to their modules."""
from __future__ import annotations

import sys

from koi import cli, human_actions, needs, ops, prompt
from koi.board import Board
from koi.commands import data_todo, deploy_todo, gate_todo, rules_todo, tests_todo, todo_list, tools_todo


def get_todo(args) -> int:
    cfg = cli._cfg(args)
    return todo_list.show(cfg, needs.items(cfg, cli._stores(cfg)[0], Board.for_config(cfg).tickets()), args)


def describe_todo(args) -> int:
    args.action, args.cmd = "show", "describe todo"  # the names the modules of the rows and `cli._missing` know
    return _one(args)


def cmd_actions(args) -> int:
    """`koi todo done|apply|answer`; without a verb: what `koi todo` can do."""
    if args.action is None:
        print("What waits for you: koi get todo\n" + cli._SUBS["todo"]._what_to_do(), end="")
        return 0
    if args.text and args.action != "answer":  # an answer's text with another verb is not silently dropped
        cli._SUBS[args.cmd].error(f"unrecognized arguments: {' '.join(args.text)} (only for `koi todo answer`)")
    return _one(args)


def _one(args) -> int:
    """One item, by the module that knows its kind."""
    if gate_todo.handles(args):
        return gate_todo.run(args)
    if deploy_todo.handles(args):  # a failed deploy: the DEPLOY pseudo ticket
        return deploy_todo.run(args)
    if tools_todo.handles(args):  # a failed tool update: the TOOLS pseudo ticket
        return tools_todo.run(args)
    if tests_todo.handles(args):  # failing tests on the git host: the TESTS pseudo ticket
        return tests_todo.run(args)
    if rules_todo.handles(args):  # a house rule an agent proposed: the RULES pseudo ticket
        return rules_todo.run(args)
    if data_todo.handles(args):
        return data_todo.run(args)
    board = Board.for_config(cli._cfg(args))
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
