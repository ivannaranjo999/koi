"""Handlers of `koi get` and `koi describe` for tickets and runs (the table is `koi.things.work`)."""
from __future__ import annotations

from koi import cli, textfmt
from koi.board import CLOSED
from koi.store import Store
from koi.things import output
from koi.views import notes as notes_view

# `koi get tickets` order: what needs you first, then closest to done; split, paused, done and dropped last.
_LS_FIRST = ("needs_human", "ready_to_merge", "testing", "review", "in_progress", "planned", "backlog")
_LS_LAST = ("split", "paused", "done", "dropped")


def _ls_rank(statuses: tuple[str, ...]) -> dict[str, int]:
    """Status -> sort rank; a workflow's own stages sit by their pipeline position (later = earlier in the list)."""
    middle = [s for s in reversed(statuses) if s not in _LS_FIRST and s not in _LS_LAST]
    order = list(_LS_FIRST[:1]) + middle + list(_LS_FIRST[1:]) + list(_LS_LAST)
    return {s: i for i, s in enumerate(order)}


def _queue_notes(snap: dict | None) -> dict[str, str]:
    """Ticket id -> the `note` of `koi get tickets -o json` (its text is an interface): running, next up, or why it waits.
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


def _ticket_rows(rows: list, snap: dict | None) -> list[dict]:
    """The fields of `-o json|yaml`."""
    notes = notes_view.with_waits(_queue_notes(snap), rows)
    return [{"id": t.id, "status": t.status, "priority": t.priority, "kind": t.kind, "title": t.title,
             "parent": t.meta.get("parent"), "note": notes.get(t.id, "")} for t in rows]


def get_tickets(args) -> int:
    """`koi get tickets`: tickets as a table with what each one waits for (from the saved queue snapshot)."""
    from koi import queue as queue_mod

    usage_error = cli._SUBS["get tickets"].error
    if args.id and (args.all or args.status or args.priority or args.bug or args.parent or args.queue):
        usage_error("a filter is for the list, not for one ticket")
    if args.queue:
        return _get_queue(args)
    cfg = cli._cfg(args)
    store, board = cli._stores(cfg)
    if args.id:
        return _get_ticket(args, cfg, store, board)
    statuses = set(_csv(args.status))
    bad = sorted(s for s in statuses if s not in board.statuses)
    if bad:
        usage_error(f"unknown status {', '.join(bad)}; one of: {', '.join(board.statuses)}")
    try:
        prios = {int(p) for p in _csv(args.priority)}
    except ValueError:
        usage_error("--priority takes numbers from 1 to 5")
    parent = board.resolve(args.parent) if args.parent else None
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
        if parent and str(t.meta.get("parent") or "") != parent:
            continue
        rows.append(t)
    rank = _ls_rank(board.statuses)
    rows.sort(key=lambda t: (rank.get(t.status, len(rank)), t.priority, t.number))
    snap = queue_mod.load(store)
    if args.output:
        output.show(args.output, _ticket_rows(rows, snap))
        return 0
    if not rows:
        return textfmt.empty("No tickets" + (" match." if statuses or prios or args.bug or parent else "."))
    print(_ls_table(rows, notes_view.of(snap, rows, bool(cli._pid_alive())), store))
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


def _get_queue(args) -> int:
    from koi import queue as queue_mod

    if args.output == "id":
        cli._SUBS["get tickets"].error("--queue has no list of ids; use -o json or -o yaml")
    cfg = cli._cfg(args)
    store, _ = cli._stores(cfg)
    snap = queue_mod.load(store)
    if snap is None:
        print("No queue yet: koi has not run a tick for this project.")
    elif args.output:
        output.show(args.output, snap)
    else:
        print(queue_mod.render_text(snap))
    return 0


def _get_ticket(args, cfg, store, board) -> int:
    """`koi get T-3`: the short card."""
    if args.output:
        from koi import queue as queue_mod

        output.show(args.output, _ticket_rows([board.get(args.id)], queue_mod.load(store))[0])
        return 0
    from koi.views import ticket_card

    print(ticket_card.render(cfg, board, store, args.id, alive=bool(cli._pid_alive())))
    return 0


def describe_ticket(args) -> int:
    """`koi describe T-3`: the reason in full, then the whole ticket."""
    cfg = cli._cfg(args)
    store, board = cli._stores(cfg)
    tid = cli._pick_ticket(args, board, "describe ticket")
    if tid is None:
        return 1
    from koi import overhead
    from koi.views import ticket as ticket_view, why

    res = overhead.ticket_resolver(store, board.resolve(tid), cfg.limits.max_resolver_runs)
    print(why.ticket(cfg, board, store, tid, bool(cli._pid_alive()), cli._gate_info()) + "\n")
    print(ticket_view.render(cfg, board, store, tid, decisions=max(1, args.limit), resolver=res and res["text"]))
    return 0


def get_runs(args) -> int:
    """`koi get runs [T-3]`: recent runs, newest first."""
    from koi.views import run_list

    store, board = cli._stores(cli._cfg(args))
    tid = board.resolve(args.ticket) if args.ticket else None
    runs = store.runs(tid, max(1, args.limit))
    if args.output:
        output.show(args.output, run_list.rows(runs))
        return 0
    if not runs:
        return textfmt.empty(f"No runs of {tid} yet." if tid else "No runs yet.")
    print(run_list.render(runs))
    return 0
