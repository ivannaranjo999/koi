"""Command handlers: koi idea (= koi create ticket), retry, pause and resume."""
from __future__ import annotations

import sys
from pathlib import Path

from koi import coauthor
from koi import ops
from koi import person_stop
from koi import prompt
from koi.board import Board
from koi.store import Store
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


def _typed(args) -> str:
    """The command as typed, for its usage error: `idea` or `create ticket`."""
    return " ".join(filter(None, (args.cmd, getattr(args, "thing", None))))


def cmd_goal(args) -> int:
    if args.text:
        cfg = cli._cfg(args)
        print(ops.create_goal(Board(cfg.board_dir), " ".join(args.text), args.details, args.priority,
                              kind="bug" if args.bug else "feature",
                              requested_by=coauthor.local_identity(cfg.repo)))
        return 0
    if not prompt.interactive(args):
        cli._missing(_typed(args), "text")
    cfg = cli._cfg_ask(args)
    made = _idea_flow(args)
    if made is None:
        print("nothing created")
        return 1
    title, details, priority = made
    print(ops.create_goal(Board(cfg.board_dir), title, details, priority, kind="bug" if args.bug else "feature",
                          requested_by=coauthor.local_identity(cfg.repo)))
    return 0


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
    """`koi idea` and `koi create ticket`: an idea for the builder, or (--ready, --role, --depends, --hotfix, --details-file) a ticket
    that is already planned or needs exact fields: the one place to add work."""
    exact = args.ready or args.role != "auto" or args.depends or args.hotfix or args.body_file
    if not exact:
        return cmd_goal(args)
    if not args.text:
        cli._missing(_typed(args), "text")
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
