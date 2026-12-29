"""Command handlers: koi idea, edit, retry, pause and resume, and what is left of show and why."""
from __future__ import annotations

import sys
from pathlib import Path

from koi import coauthor, dropped
from koi import ops, ops_status
from koi import person_stop
from koi import prompt
from koi import textfmt
from koi.board import Board
from koi.store import Store
from koi import cli
from koi.commands import daemon
from koi import gates
from koi.commands import drop_cmd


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


def cmd_show(args) -> int:
    cfg = cli._cfg(args)
    store, board = cli._stores(cfg)
    if args.id == "release":
        from koi.views.ticket import release_text, release_waiting

        print(release_waiting(cfg, store, board) + "\n")
        print(release_text(store, max(1, args.limit)))
        return 0
    if not board.summary_path.is_file():
        return textfmt.empty(f"No project summary yet: an agent writes {board.summary_path} during its first runs.")
    text = board.summary_path.read_text()
    print(text, end="" if text.endswith("\n") else "\n")
    return 0


def cmd_why(args) -> int:
    from koi.views import why

    if args.id == "usage":  # about the whole koi: no project needed
        try:
            name = cli._cfg(args).name
        except SystemExit:
            if args.project:
                raise
            name = None
        print(why.usage(name, bool(cli._pid_alive()), daemon._gate_info(), daemon._speed_facts()))
        return 0
    store, _ = cli._stores(cli._cfg(args))
    print(ops_status.decisions_text(store, None, max(1, args.limit), kind="release"))
    return 0


def _refused(board: Board, tid: str, status: str) -> bool:
    """True (and says why) when `tid` is dropped, or marking it done by hand would skip its open approval gate."""
    why = dropped.leave_refusal(t := board.get(tid)) or (gates.skip_refusal(t) if status == "done" else "")
    if why:
        print(f"koi: {why}", file=sys.stderr)
    return bool(why)


def _stops(cfg, board: Board, tid: str) -> str:
    """What the running koi will stop after this status change, to add to the answer."""
    return person_stop.notice(cfg, Store(cfg.db_path), board, tid, bool(cli._pid_alive()))


def cmd_retry(args) -> int:
    board = Board.for_config(cli._cfg(args))
    tid = cli._pick_ticket(args, board, "retry", first=("needs_human",))
    if tid is None:
        return 1
    print(ops.retry(board, tid, args.note, args.to, workflow=cli._cfg(args).workflow))
    return 0


def cmd_move(args) -> int:
    """`koi edit [ID]` without options, in a terminal: ask for the ticket and its new status."""
    cfg = cli._cfg(args)
    board = Board.for_config(cfg)
    tid = cli._pick_ticket(args, board, "edit")
    if tid is None:
        return 1
    cur = board.get(tid).status
    opts = list(board.statuses)
    status = opts[prompt.choose(f"Move {tid} to which status?", opts, default=opts.index(cur) if cur in opts else None)]
    if status == "dropped":
        args.id = tid
        return drop_cmd.cmd_drop(args)
    if _refused(board, tid, status):
        return 1
    print(ops.set_status(board, tid, status, f"moved to {status}") + _stops(cfg, board, tid))
    return 0


def cmd_pause(args) -> int:
    cfg = cli._cfg(args)
    store, board = cli._stores(cfg)
    print(ops.pause(store, board, args.id) + (_stops(cfg, board, args.id) if args.id else ""))
    return 0


def cmd_resume(args) -> int:
    cfg = cli._cfg(args)
    store, board = cli._stores(cfg)
    print(ops.resume(store, board, args.id, args.force, workflow=cfg.workflow))
    return 0


def cmd_idea(args) -> int:
    """`koi idea`: an idea for the builder, or (--ready, --role, --depends, --hotfix, --details-file) a ticket
    that is already planned or needs exact fields: the one place to add work."""
    exact = args.ready or args.role != "auto" or args.depends or args.hotfix or args.body_file
    if not exact:
        return cmd_goal(args)
    if not args.text:
        cli._missing("idea", "text")
    cfg = cli._cfg(args)
    body = Path(args.body_file).read_text() if args.body_file else ""
    if args.details:
        body = (body.rstrip() + "\n\n" if body else "") + f"## Details\n{args.details}\n"
    board = Board(cfg.board_dir)
    deps = [board.resolve(d) for d in args.depends.split(",") if d.strip()] if args.depends else []
    t = board.create(" ".join(args.text), body, status="planned" if args.ready else "backlog",
                     role=args.role, priority=args.priority, depends_on=deps,
                     kind="bug" if args.bug else "feature", requested_by=coauthor.local_identity(cfg.repo),
                     **({"hotfix": True} if args.hotfix else {}))
    print(f"{t.id} created [{t.status}]" + (" as a bug" if t.kind == "bug" else ""))
    return 0


def cmd_edit(args) -> int:
    """`koi edit ID`: priority, kind, title and status in one command (the dashboard's ticket actions)."""
    cfg = cli._cfg(args)
    store, board = cli._stores(cfg)
    if args.priority is None and args.kind is None and args.title is None and args.status is None and args.without is None:
        if not prompt.interactive(args):
            cli._SUBS["edit"].error("say what to change: --priority N, --kind K, --title T, --without T-3 or --status S")
        return cmd_move(args)
    tid = cli._pick_ticket(args, board, "edit")
    if tid is None:
        return 1
    t = board.get(tid)
    if args.priority is not None:
        if not 1 <= args.priority <= 5:
            cli._SUBS["edit"].error("--priority takes a number from 1 (most urgent) to 5")
        if t.status not in ("backlog", "planned"):
            print(f"koi: {t.id} is {t.status}: priority can only change while a ticket is backlog or planned",
                  file=sys.stderr)
            return 1
    if args.status is not None and args.status not in board.statuses:
        titles = {s.id: s.title for s in cfg.workflow.stages}
        legend = "\n".join(f"  {s:<14} {titles.get(s) or cli.CHOICE_HELP['edit']['status'].get(s, '')}".rstrip()
                           for s in board.statuses)
        cli._SUBS["edit"].error(f"invalid status: {args.status!r}\nstatus is one of:\n{legend}")
    if args.status is not None and _refused(board, t.id, args.status):
        return 1  # before any other change: a refused command changes nothing
    if args.title is not None:
        title = " ".join(args.title.split())
        if not title:
            cli._SUBS["edit"].error("--title must not be empty")
        board.update(t.id, title=title, log=f"human: title -> {title}")
        print(f"{t.id} title: {title}")
    if args.priority is not None:
        print(ops.set_priority(board, t.id, args.priority))
    if args.kind is not None:
        print(ops.set_kind(board, t.id, args.kind))
    if args.without is not None and drop_cmd.without(board, t.id, args.without):
        return 1
    if args.status == "dropped":
        args.id = t.id
        return drop_cmd.cmd_drop(args)
    if args.status is not None:
        if args.status == "done":
            print(ops.mark_done(cfg, store, board, t.id, "marked done") + _stops(cfg, board, t.id))
        else:
            print(ops.set_status(board, t.id, args.status, f"moved to {args.status}") + _stops(cfg, board, t.id))
    return 0
