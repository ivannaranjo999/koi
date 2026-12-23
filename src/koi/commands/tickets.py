"""Command handlers: koi idea/ls/show/edit/retry/pause/resume/todo, and the older goal/new/why/queue/done/move/actions."""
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
from koi.commands import answers_cmd, data_todo, deploy_todo, tools_todo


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
    limit = max(1, getattr(args, "limit", 5) or 5)
    if (args.id or "").lower() == "release":
        from koi.views.ticket import release_text

        print(release_text(store, limit))
        return 0
    tid = cli._pick_ticket(args, board, "show")
    if tid is None:
        return 1
    from koi import overhead

    res = overhead.ticket_resolver(store, normalize_id(tid), cfg.limits.max_resolver_runs)
    from koi.views import ticket as ticket_view

    print(ticket_view.render(cfg, board, store, tid, decisions=limit, resolver=res and res["text"]))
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
    from koi.views.ticket import decisions_table
    from koi.textfmt import plain

    decs = store.decisions(tid, max(1, args.limit))
    print(decisions_table(decs) if decs else f"No decisions recorded for {tid} yet.")
    if res:
        print(plain(res["text"]))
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
    for rows_of in (answers_cmd, deploy_todo, tools_todo, data_todo):  # pseudo tickets have no file: keep them from `Board.get`
        if rows_of.handles(args):
            return rows_of.run(args)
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
    from koi import textfmt

    rows = ops.open_human_actions(board) + deploy_todo.rows(cfg) + tools_todo.rows(cfg) + data_todo.rows(cfg)
    if not rows:
        return answers_cmd.show_open(board, args)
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


# `koi ls` order: what needs you first, then closest to done; split, paused and done last.
_LS_FIRST = ("needs_human", "ready_to_merge", "testing", "review", "in_progress", "planned", "backlog")
_LS_LAST = ("split", "paused", "done")


def _ls_rank(statuses: tuple[str, ...]) -> dict[str, int]:
    """Status -> sort rank; a workflow's own stages sit by their pipeline position (later = earlier in the list)."""
    middle = [s for s in reversed(statuses) if s not in _LS_FIRST and s not in _LS_LAST]
    order = list(_LS_FIRST[:1]) + middle + list(_LS_FIRST[1:]) + list(_LS_LAST)
    return {s: i for i, s in enumerate(order)}


def _queue_notes(snap: dict | None) -> dict[str, str]:
    """Ticket id -> one short note from the saved queue snapshot: running, next up, or why it waits."""
    from koi import queue as queue_mod

    notes: dict[str, str] = {}
    if not snap:
        return notes
    g = queue_mod._g
    for r in g(snap, "running", []) or []:
        notes[str(g(r, "id"))] = f"running: {g(r, 'role') or '-'}" + (f" ({g(r, 'model')})" if g(r, "model") else "")
    for e in g(snap, "next", []) or []:
        notes.setdefault(str(g(e, "id")), f"next #{g(e, 'rank', '-')}")
    for grp in g(snap, "waiting", []) or []:
        code = str(g(grp, "code", ""))
        for e in g(grp, "entries", []) or []:
            tid = str(g(e, "id"))
            if tid in notes:
                continue
            reason = next((r for r in g(e, "reasons", []) or [] if g(r, "code") == code), None)
            info = queue_mod.CODES.get(code)
            # a gate holds every ticket: its long sentence is printed once above the table, here the short title
            text = info.title if info and info.group in ("gate", "pause") else (g(reason, "text") if reason else None)
            if not text and info:
                text = info.title
            # a gate holds every ticket: its short title alone ("paused for usage"); else what it waits for
            notes[tid] = (text or code).lower() if info and info.group in ("gate", "pause") else f"waits: {text or code}"
    return notes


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
        elif t.status == "done" and not args.all:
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
    notes = answers_cmd.with_waits(_queue_notes(snap), rows)
    if args.json:
        print(json.dumps([{"id": t.id, "status": t.status, "priority": t.priority, "kind": t.kind,
                           "title": t.title, "parent": t.meta.get("parent"), "note": notes.get(t.id, "")}
                          for t in rows], indent=2))
        return 0
    from koi import textfmt

    if not rows:
        return textfmt.empty("No tickets" + (" match." if statuses or prios or args.bug or parent else "."))
    print(textfmt.table(["ID", "STATUS", "P", "KIND", "TITLE", "NOTE"],
                        [(t.id, t.status, t.priority, t.kind, t.title, notes.get(t.id, "")) for t in rows],
                        flex=4, right=[2]))
    return 0


def cmd_edit(args) -> int:
    """`koi edit ID`: priority, kind, title and status in one command (the dashboard's ticket actions)."""
    cfg = cli._cfg(args)
    store, board = cli._stores(cfg)
    if args.priority is None and args.kind is None and args.title is None and args.status is None:
        if not prompt.interactive(args):
            cli._SUBS["edit"].error("say what to change: --priority N, --kind K, --title T or --status S")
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
    if args.status is not None:
        if args.status == "done":
            print(ops.mark_done(cfg, store, board, t.id, "marked done"))
        else:
            print(ops.set_status(board, t.id, args.status, f"moved to {args.status}"))
    return 0
