"""Command handlers: koi idea/ls/show/edit/retry/pause/resume, and the older goal/new/why/queue/done/move."""
from __future__ import annotations

import sys
from pathlib import Path

from koi import coauthor, dropped
from koi import ops
from koi import person_stop
from koi import prompt
from koi import textfmt
from koi.board import CLOSED, Board
from koi.board import normalize_id
from koi.store import Store
from koi import cli
from koi import gates
from koi.commands import answers_cmd, drop_cmd
from koi.views import notes as notes_view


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
    asked = getattr(args, "limit", None)  # -n is about the decisions, so it asks for the full view
    limit = max(1, asked or 5)
    if (args.id or "").lower() == "release":
        from koi.views.ticket import release_text, release_waiting

        print(release_waiting(cfg, store, board) + "\n")
        print(release_text(store, limit))
        return 0
    if (args.id or "").lower() == "summary":
        if not board.summary_path.is_file():
            return textfmt.empty(f"No project summary yet: an agent writes {board.summary_path} during its first runs.")
        text = board.summary_path.read_text()
        print(text, end="" if text.endswith("\n") else "\n")
        return 0
    tid = cli._pick_ticket(args, board, "show")
    if tid is None:
        return 1
    if asked is None and not getattr(args, "full", False):
        from koi.views import ticket_card

        print(ticket_card.render(cfg, board, store, tid, alive=bool(cli._pid_alive())))
        return 0
    from koi import overhead
    from koi.views import ticket as ticket_view

    res = overhead.ticket_resolver(store, normalize_id(tid), cfg.limits.max_resolver_runs)
    print(ticket_view.render(cfg, board, store, tid, decisions=limit, resolver=res and res["text"]))
    return 0


def cmd_why(args) -> int:
    from koi.views import why

    what = (args.id or "").lower()
    if what == "usage":  # about the whole koi: no project needed
        try:
            name = cli._cfg(args).name
        except SystemExit:
            if args.project:
                raise
            name = None
        print(why.usage(name, bool(cli._pid_alive()), cli._gate_info(), cli._speed_facts()))
        return 0
    cfg = cli._cfg(args)
    store, board = cli._stores(cfg)
    if what == "release":
        print(ops.decisions_text(store, None, max(1, args.limit), kind="release"))
        return 0
    tid = cli._pick_ticket(args, board, "why")
    if tid is None:
        return 1
    from koi import overhead

    res = overhead.ticket_resolver(store, normalize_id(tid), cfg.limits.max_resolver_runs)
    print(why.ticket(cfg, board, store, tid, bool(cli._pid_alive()), cli._gate_info(), decisions=max(1, args.limit),
                     resolver=res and res["text"]))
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


def _refused(board: Board, tid: str, status: str) -> bool:
    """True (and says why) when `tid` is dropped, or marking it done by hand would skip its open approval gate."""
    why = dropped.leave_refusal(t := board.get(tid)) or (gates.skip_refusal(t) if status == "done" else "")
    if why:
        print(f"koi: {why}", file=sys.stderr)
    return bool(why)


def _stops(cfg, board: Board, tid: str) -> str:
    """What the running koi will stop after this status change, to add to the answer."""
    return person_stop.notice(cfg, Store(cfg.db_path), board, tid, bool(cli._pid_alive(cfg)))


def cmd_set_status(args, status: str, note: str) -> int:
    cfg = cli._cfg(args)
    board = Board.for_config(cfg)
    tid = cli._pick_ticket(args, board, args.cmd, skip=CLOSED)
    if tid is None or _refused(board, tid, status):
        return 1
    if status == "done":
        store, board = cli._stores(cfg)
        print(ops.mark_done(cfg, store, board, tid, note) + _stops(cfg, board, tid))
    else:
        print(ops.set_status(board, tid, status, note) + _stops(cfg, board, tid))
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
    store, board = cli._stores(cli._cfg(args))
    print(ops.resume(store, board, args.id, args.force))
    return 0


def cmd_idea(args) -> int:
    """`koi idea`: an idea for the planner, or (--ready, --role, --depends, --hotfix, --details-file) a ticket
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
    deps = [normalize_id(d) for d in args.depends.split(",") if d.strip()] if args.depends else []
    t = Board(cfg.board_dir).create(" ".join(args.text), body, status="planned" if args.ready else "backlog",
                                    role=args.role, priority=args.priority, depends_on=deps,
                                    kind="bug" if args.bug else "feature",
                                    requested_by=coauthor.local_identity(cfg.repo),
                                    **({"hotfix": True} if args.hotfix else {}))
    print(f"{t.id} created [{t.status}]" + (" as a bug" if t.kind == "bug" else ""))
    return 0


# `koi ls` order: what needs you first, then closest to done; split, paused, done and dropped last.
_LS_FIRST = ("needs_human", "ready_to_merge", "testing", "review", "in_progress", "planned", "backlog")
_LS_LAST = ("split", "paused", "done", "dropped")


def _ls_rank(statuses: tuple[str, ...]) -> dict[str, int]:
    """Status -> sort rank; a workflow's own stages sit by their pipeline position (later = earlier in the list)."""
    middle = [s for s in reversed(statuses) if s not in _LS_FIRST and s not in _LS_LAST]
    order = list(_LS_FIRST[:1]) + middle + list(_LS_FIRST[1:]) + list(_LS_LAST)
    return {s: i for i, s in enumerate(order)}


def _queue_notes(snap: dict | None) -> dict[str, str]:
    """Ticket id -> the `note` of `koi ls --json` (its text is an interface): running, next up, or why it waits.
    The tables show the short words of `views.notes` instead."""
    from koi import queue as queue_mod, queue_places

    def text(p) -> str:
        if p.kind == "running":
            return f"running: {p.role or '-'}" + (f" ({p.model})" if p.model else "")
        if p.kind == "next":
            return f"next #{p.rank}"
        info = queue_mod.CODES.get(p.code)
        if info and info.group in ("gate", "pause"):  # a gate holds every ticket: its short title alone
            return (info.title or p.code).lower()
        own = queue_mod._g(p.reason, "text") if p.reason else None
        return f"waits: {own or (info.title if info else '') or p.code}"

    return {i: text(p) for i, p in queue_places.places(snap).items() if p.kind != "line"}


def _csv(values) -> list[str]:
    return [x.strip() for v in values or [] for x in str(v).split(",") if x.strip()]


def cmd_ls(args) -> int:
    """`koi ls`: tickets as a table with what each one waits for (from the saved queue snapshot)."""
    import json

    from koi import queue as queue_mod

    if args.queue:
        return cmd_queue(args)
    cfg = cli._cfg(args)
    store, board = cli._stores(cfg)
    statuses = set(_csv(args.status))
    bad = sorted(s for s in statuses if s not in board.statuses)
    if bad:
        cli._SUBS["ls"].error(f"unknown status {', '.join(bad)}; one of: {', '.join(board.statuses)}")
    try:
        prios = {int(p) for p in _csv(args.priority)}
    except ValueError:
        cli._SUBS["ls"].error("--priority takes numbers from 1 to 5")
    parent = normalize_id(args.parent) if args.parent else None
    rows = []
    for t in board.tickets():
        if statuses:
            if t.status not in statuses:
                continue
        elif t.status in CLOSED and not args.all:
            continue
        if prios and t.priority not in prios:
            continue
        if args.bug and t.kind != "bug":
            continue
        if parent and normalize_id(str(t.meta.get("parent") or "")) != parent:
            continue
        rows.append(t)
    rank = _ls_rank(board.statuses)
    rows.sort(key=lambda t: (rank.get(t.status, len(rank)), t.priority, t.id))
    if args.quiet:
        print("\n".join(t.id for t in rows))
        return 0
    snap = queue_mod.load(store)
    if args.json:
        notes = answers_cmd.with_waits(_queue_notes(snap), rows)
        print(json.dumps([{"id": t.id, "status": t.status, "priority": t.priority, "kind": t.kind,
                           "title": t.title, "parent": t.meta.get("parent"), "note": notes.get(t.id, "")}
                          for t in rows], indent=2))
        return 0
    if not rows:
        return textfmt.empty("No tickets" + (" match." if statuses or prios or args.bug or parent else "."))
    print(_ls_table(rows, notes_view.of(snap, rows, bool(cli._pid_alive(cfg))), store))
    return 0


def _ls_table(rows: list, notes: dict, store: Store) -> str:
    """The title last with all the room that is left; kind and cost only on a wide terminal (docs/glance.md)."""
    uni, wide = textfmt.symbols(), textfmt.width() >= notes_view.WIDE
    heads = ["ID", "P", *(["KIND"] if wide else []), "STAGE", "NOW", *(["COST"] if wide else []), "TITLE"]
    body = []
    for t in rows:
        cost = store.cost_for_ticket(t.id) if wide else 0
        note = notes[t.id].text(uni) if t.id in notes else "-"
        body.append((t.id, t.priority, *([t.kind] if wide else []), notes_view.stage(t.status), note,
                     *([textfmt.usd(cost) if cost else "-"] if wide else []), t.title))
    return textfmt.table(heads, body, flex=len(heads) - 1, shrink=[heads.index("NOW")], right=[1, 5] if wide else [1])


def cmd_edit(args) -> int:
    """`koi edit ID`: priority, kind, title and status in one command (the dashboard's ticket actions)."""
    cfg = cli._cfg(args)
    store, board = cli._stores(cfg)
    if args.priority is None and args.kind is None and args.title is None and args.status is None and args.without is None:
        if not prompt.interactive(args):
            cli._SUBS["edit"].error("say what to change: --priority N, --kind K, --title T, --without T-3 or --status S")
        args.status = None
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
        legend = "\n".join(f"  {s:<14} {titles.get(s) or cli.CHOICE_HELP['move']['status'].get(s, '')}".rstrip()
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
