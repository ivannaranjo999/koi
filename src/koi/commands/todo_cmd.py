"""What waits for a person: `koi get todo` lists everything `koi.needs` finds (`todo_list`), `koi describe todo` shows one
item, `koi approve` says yes to one, `koi delete todo` takes one off the list without doing it (`koi answer`: `answer_cmd`).
The rows of a pseudo ticket (DATA, DEPLOY, ...) go to their modules, with `args.action` = show, approve or dismiss."""
from __future__ import annotations

import sys

from koi import ci_results, cli, data_requests, deploy_jobs, human_actions, image_need, needs, ops, prompt, rule_proposals, tool_approval, tool_update
from koi.board import Board
from koi.commands import data_todo, deploy_todo, gate_todo, image_todo, project_tools_todo, rules_todo, tests_todo, todo_list, tools_todo

# A failed deploy, a failed tool update, language versions the agent image lacks, failing tests on the git host, a proposed house rule, project
# tools to build, data for agents.
_PSEUDO = {deploy_jobs.TICKET: deploy_todo.run, tool_update.TICKET: tools_todo.run, ci_results.TICKET: tests_todo.run,
           image_need.TICKET: image_todo.run, rule_proposals.TICKET: rules_todo.run,
           tool_approval.TICKET: project_tools_todo.run, data_requests.TICKET: data_todo.run}


def get_todo(args) -> int:
    cfg = cli._cfg(args)
    return todo_list.show(cfg, needs.items(cfg, cli._stores(cfg)[0], Board.for_config(cfg).tickets()), args)


def describe_todo(args) -> int:
    args.action, args.cmd = "show", "describe todo"  # the names the modules of the rows and `cli._missing` know
    return _one(args)


def delete_todo(args) -> int:
    args.action, args.cmd = "dismiss", "delete todo"
    return _one(args)


def cmd_approve(args) -> int:
    args.action = "approve"
    if args.only is not None and args.id.upper() != data_requests.TICKET:
        cli._SUBS["approve"].error(f"--only is for {data_requests.TICKET}: koi approve {data_requests.TICKET} A1 --only 1,3")
    if args.id.upper() not in _PSEUDO and not args.action_id:
        args.action_id = _only_item(args)
        if args.action_id is None:
            return 1
    return _one(args)


def _only_item(args) -> str | None:
    """The one item of a ticket that waits for a yes; None (and says why) when there is none or more than one."""
    cfg = cli._cfg(args)
    store, board = cli._stores(cfg)
    t = board.get(args.id)
    items = needs.ticket_items(cfg, store, [t])
    found = [n for n in items if n.kind in ("gate", "action")]
    if t.status == needs.NEEDS_HUMAN and any(n.kind == "hold" and needs.wants_answer(n.raw["reason"]) for n in items):
        print(f"koi: {t.id} waits for your answer, not for an OK: {needs.answer_command(t.id)}; nothing changed", file=sys.stderr)
    elif len(found) == 1:
        return found[0].id
    elif found:
        print(f"koi: {t.id} has {len(found)} open items, say which one; nothing changed\n"
              + "\n".join(f"  {n.command}   {needs.item_text(n)}" for n in found), file=sys.stderr)
    else:
        other = f"; it goes on with: {items[0].command}" if items else ""
        print(f"koi: nothing on {t.id} waits for your OK{other}", file=sys.stderr)
    return None


def _one(args) -> int:
    """One item, by the module that knows its kind."""
    if run := _PSEUDO.get(args.id.upper()):
        return run(args)
    if not args.action_id:
        cli._missing(args.cmd, "ticket, item id")
    if gate_todo.is_gate(args.action_id):
        return gate_todo.run(args)
    if args.action == "show":
        return data_todo.run(args)
    return _action(args)


def _action(args) -> int:
    """An action of a ticket: a yes writes the setting it asks for, when it has one, and marks it done."""
    board = Board.for_config(cli._cfg(args))
    try:
        t = board.get(args.id)
        a = next((x for x in human_actions.actions(t) if str(x["id"]).upper() == args.action_id.upper()), None)
        if a is None:
            raise KeyError(f"no action {args.action_id!r} on {t.id}")
        apply = args.action == "approve" and bool(a.get("setting"))
        if apply and not _confirmed(t.id, a, args.yes):
            return 1
        print(ops.resolve_human_action(board, t.id, str(a["id"]), apply=apply))
    except KeyError as e:
        print(f"koi: {e.args[0]}", file=sys.stderr)
        return 1
    except ValueError as e:
        print(f"koi: {e}; nothing changed", file=sys.stderr)
        return 1
    return 0


def _confirmed(tid: str, a: dict, yes: bool) -> bool:
    """Shows the setting of an action and asks. ValueError: koi cannot write it."""
    try:
        scope, value = human_actions.check_setting(a)
    except ValueError as e:
        raise ValueError(f"{e}. Set by hand already? {human_actions.command(tid, a)}") from e
    st = a["setting"]
    where = scope + (f" {st['name']}" if st.get("name") else "")
    if yes or prompt.confirm(f"Set {st['key']} = {value!r} ({where}) and resolve {a['id']}?", False):
        return True
    print("nothing changed")
    return False
