"""Command handlers: koi goal/idea/new/show/why/queue/done/retry/move/pause/resume/actions."""
from __future__ import annotations

import sys
from pathlib import Path

from koi import coauthor
from koi import human_actions
from koi import ops
from koi import prompt
from koi.board import Board
from koi.board import normalize_id
from koi import cli


def _idea_flow(args) -> tuple[str, str | None, int] | None:
    while True:
        title = prompt.ask("Title (one line)")
        if title:
            break
        print("  a title is needed")
    details = args.details
    if details is None:
        details = prompt.ask_multiline("Details") or None
    while True:
        pr = prompt.ask("Priority 1-5 (1 = most urgent)", str(args.priority))
        if pr.isdigit() and 1 <= int(pr) <= 5:
            break
        print("  please enter a number from 1 to 5")
    priority = int(pr)
    if priority != 1 and prompt.confirm("Urgent? (makes it priority 1)", False):
        priority = 1
    print(f"\nSummary:\n  title:    {title}\n  priority: {priority}\n  details:  "
          + (details.replace("\n", "\n            ") if details else "(none)"))
    if not prompt.confirm("Create it?", True):
        return None
    return title, details, priority


def cmd_goal(args) -> int:
    if args.text:
        cfg = cli._cfg(args)
        print(ops.create_goal(Board(cfg.board_dir), " ".join(args.text), args.details, args.priority,
                              kind="bug" if args.bug else "feature",
                              requested_by=coauthor.local_identity(cfg.repo)))
        return 0
    if not prompt.interactive(args):
        cli._missing(args.cmd, "text")
    cfg = cli._cfg_ask(args)
    made = _idea_flow(args)
    if made is None:
        print("nothing created")
        return 1
    title, details, priority = made
    print(ops.create_goal(Board(cfg.board_dir), title, details, priority, kind="bug" if args.bug else "feature",
                          requested_by=coauthor.local_identity(cfg.repo)))
    return 0


def cmd_new(args) -> int:
    cfg = cli._cfg(args)
    body = Path(args.body_file).read_text() if args.body_file else ""
    deps = [normalize_id(d) for d in args.depends.split(",")] if args.depends else []
    t = Board(cfg.board_dir).create(" ".join(args.title), body, status=args.status, role=args.role,
                                    priority=args.priority, depends_on=deps,
                                    **({"hotfix": True} if args.hotfix else {}))
    print(f"{t.id} created [{t.status}] {t.path}")
    return 0


def cmd_show(args) -> int:
    cfg = cli._cfg(args)
    store, board = cli._stores(cfg)
    tid = cli._pick_ticket(args, board, "show")
    if tid is None:
        return 1
    print(ops.show_text(cfg, board, store, tid))
    return 0


def cmd_why(args) -> int:
    cfg = cli._cfg(args)
    store, board = cli._stores(cfg)
    if (args.id or "").lower() == "release":
        print(ops.decisions_text(store, None, max(1, args.limit), kind="release"))
        return 0
    tid = cli._pick_ticket(args, board, "why")
    if tid is None:
        return 1
    from koi import overhead
    tid = normalize_id(tid)
    res = overhead.ticket_resolver(store, tid, cfg.limits.max_resolver_runs)
    print(ops.decisions_text(store, tid, max(1, args.limit), resolver=res and res["text"]))
    return 0


def cmd_queue(args) -> int:
    import json

    from koi import queue as queue_mod

    cfg = cli._cfg(args)
    store, _ = cli._stores(cfg)
    snap = queue_mod.load(store)
    if snap is None:
        print("No queue yet: koi has not run a tick for this project.")
    else:
        print(json.dumps(snap, indent=2) if args.json else queue_mod.render_text(snap))
    return 0


def cmd_set_status(args, status: str, note: str) -> int:
    cfg = cli._cfg(args)
    board = Board.for_config(cfg)
    tid = cli._pick_ticket(args, board, args.cmd, skip=("done",))
    if tid is None:
        return 1
    if status == "done":
        store, board = cli._stores(cfg)
        print(ops.mark_done(cfg, store, board, tid, note))
    else:
        print(ops.set_status(board, tid, status, note))
    return 0


def cmd_actions(args) -> int:
    board = Board.for_config(cli._cfg(args))
    if args.action in ("resolve", "apply"):
        apply = args.action == "apply"
        if not args.id or not args.action_id:
            cli._missing(f"actions {args.action}", "ticket, action id")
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
    rows = ops.open_human_actions(board)
    if not rows:
        print("no open human actions")
    for t, a in rows:
        print(f"{t.id} {a['id']}{' [blocking]' if a.get('blocking') else ''} {a.get('what', '')}")
        for k in ("why", "how"):
            if a.get(k):
                print(f"    {k}: {a[k]}")
    return 0


def cmd_retry(args) -> int:
    board = Board.for_config(cli._cfg(args))
    tid = cli._pick_ticket(args, board, "retry", first=("needs_human",))
    if tid is None:
        return 1
    print(ops.retry(board, tid, args.note, args.to, workflow=cli._cfg(args).workflow))
    return 0


def cmd_move(args) -> int:
    cfg = cli._cfg(args)
    board = Board.for_config(cfg)
    if not args.id and not prompt.interactive(args):
        cli._missing("move", "id, status")
    tid = cli._pick_ticket(args, board, "move")
    if tid is None:
        return 1
    status = args.status
    if not status:
        if not prompt.interactive(args):
            cli._missing("move", "status")
        cur = board.get(tid).status
        opts = list(board.statuses)
        status = opts[prompt.choose(f"Move {tid} to which status?", opts,
                                    default=opts.index(cur) if cur in opts else None)]
    if status not in board.statuses:
        titles = {s.id: s.title for s in cfg.workflow.stages}
        legend = "\n".join(f"  {s:<14} {titles.get(s) or cli.CHOICE_HELP['move']['status'].get(s, '')}".rstrip()
                           for s in board.statuses)
        cli._SUBS["move"].error(f"invalid status: {status!r}\nstatus is one of:\n{legend}")
    print(ops.set_status(board, tid, status, f"moved to {status}"))
    return 0


def cmd_pause(args) -> int:
    store, board = cli._stores(cli._cfg(args))
    print(ops.pause(store, board, args.id))
    return 0


def cmd_resume(args) -> int:
    store, board = cli._stores(cli._cfg(args))
    print(ops.resume(store, board, args.id, args.force))
    return 0
