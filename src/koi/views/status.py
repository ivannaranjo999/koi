"""`koi status`: a summary like `docker info` (Key: value), the tickets in flight and the latest events."""
from __future__ import annotations

import datetime as dt

from koi import pause as pause_mod
from koi.textfmt import kv, plain, section, table, when

# statuses `koi status` lists by default (the rest are counted only; `koi ls` lists everything)
QUIET = ("backlog", "done", "split", "paused")


def _int(v):
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def usage_line(usage, cfg, now: dt.datetime | None = None) -> str | None:
    """`session 31%, week 93% (85% of the week elapsed, +8, limit +10)`; None without a reading."""
    if not usage or not usage.windows:
        return None
    from koi.budget import WEEK_SECONDS

    now = now or dt.datetime.now(dt.timezone.utc)
    parts = []
    if usage.session:
        parts.append(f"session {usage.session.pct:.0f}%" + ("" if usage.session.resets else " (reset time unknown)"))
    for w in usage.weeks:
        txt = f"week {w.pct:.0f}%"
        if w.resets is not None and 0 < (left := (w.resets - now).total_seconds()) <= WEEK_SECONDS:
            elapsed = (1 - left / WEEK_SECONDS) * 100
            txt += (f" ({elapsed:.0f}% of the week elapsed, {w.pct - elapsed:+.0f}, "
                    f"limit +{cfg.billing.pace_week_slow * 100:.0f})")
        elif w.resets is None:
            txt += " (reset time unknown)"
        parts.append(txt)
    return ", ".join(parts)


def agents_line(cfg, store, alive: bool, gate_info, speed) -> str:
    """How many agents run and, when fewer than allowed, the one reason."""
    from koi import ops

    sp = speed if isinstance(speed, dict) else {}
    gi = gate_info if isinstance(gate_info, dict) else {}
    running = _int(sp.get("running"))
    if running is None:
        running = _int(gi.get("running"))
    if running is None:
        running = len(store.active_runs())
    mx = _int(sp.get("max")) or _int(gi.get("max")) or cfg.billing.max_parallel
    p = pause_mod.pause_state(store)
    if p:
        return plain(pause_mod.pause_text(p))
    if not alive:
        return f"0 of {mx} (koi is stopped; start it with koi up -d)"
    info = ops.speed_info(gate_info, running=running, mx=mx, paused=False, same_file=_int(sp.get("same_file")) or 0,
                          uncapped=sp.get("uncapped"), ready=_int(sp.get("ready")), held=sp.get("held"))
    if info["cause"] == "full":
        return f"{running} of {mx}"
    return plain(info["text"])


def counts_line(board) -> str:
    n: dict[str, int] = {}
    for t in board.tickets():
        if t.status != "done":
            n[t.status] = n.get(t.status, 0) + 1
    order = [s for s in board.statuses if s in n] + sorted(s for s in n if s not in board.statuses)
    return ", ".join(f"{n[s]} {s.replace('_', ' ')}" for s in order) or "none open"


def warnings(cfg, store) -> list[str]:
    out = []
    if cfg.runner.kind == "docker":
        from koi import lifecycle

        st = lifecycle.image_state(cfg.runner.image)
        if st["exists"] and (st["stale"] or st.get("label_missing")):
            out.append(plain(lifecycle.STALE_IMAGE_TEXT if st["stale"] else lifecycle.STALE_LABEL_TEXT))
    from koi import autoideas

    for a in autoideas.cached_alerts(store)[:5]:
        out.append(plain(str(a["text"]).split(" (fix:")[0]))
    from koi.textfmt import clip, width

    return [clip(w, max(40, width() - 12)) for w in out]


def in_flight(cfg, store, board, all_open: bool = False) -> str:
    from koi import queue as queue_mod
    from koi.commands.answers_cmd import with_waits
    from koi.commands.tickets import _ls_rank, _queue_notes

    notes = _queue_notes(queue_mod.load(store))
    for r in store.active_runs():
        if r["role"] == "command":  # a command stage: the snapshot names it by its stage, as koi ls does
            continue
        notes[r["ticket_id"]] = f"running: {r['role']} (run {r['id']})"
    rows = [t for t in board.tickets() if t.status != "done" and (all_open or t.status not in QUIET)]
    notes = with_waits(notes, rows)
    rank = _ls_rank(board.statuses)
    rows.sort(key=lambda t: (rank.get(t.status, len(rank)), t.priority, t.id))
    return table(["ID", "STATUS", "P", "KIND", "COST", "TITLE", "NOTE"],
                 [(t.id, t.status, t.priority, t.kind, f"${c:.2f}" if (c := store.cost_for_ticket(t.id)) else "-",
                   t.title, notes.get(t.id, "")) for t in rows], flex=5, right=[2, 4]) if rows else ""


def recent(store, n: int = 5) -> str:
    events = list(reversed(store.events(n)))
    return table(["TIME", "TICKET", "KIND", "EVENT"],
                 [(when(e["ts"]), e["ticket_id"] or "-", e["kind"],
                   plain(e["message"].splitlines()[0]) if e["message"] else "") for e in events], flex=3) if events else ""


def render(cfg, store, board, alive: bool, all_open: bool = False, usage=None, gate_info=None, speed=None) -> str:
    from koi import deploy_jobs, gates, ops, remote_data_jobs, tool_update
    from koi.commands.answers_cmd import wait_note
    from koi.questions import waiting

    needs = len(ops.open_human_actions(board)) + sum(len(waiting(t)) for t in board.tickets() if wait_note(t))
    needs += sum(1 for t in board.tickets() if gates.open_gate(t))
    broken = board.broken()
    deploys_failed = deploy_jobs.failures(cfg, store)
    tools_failed = tool_update.failures(cfg)
    fetches_failed = remote_data_jobs.failures(cfg, store)
    needs += len(deploys_failed) + len(tools_failed) + len(fetches_failed)
    head = kv([
        ("Project", f"{cfg.name} ({cfg.billing.mode}, {cfg.runner.kind} runner)"),
        ("State", "running" if alive else "stopped"),
        ("Agents", agents_line(cfg, store, alive, gate_info, speed)),
        ("Usage", usage_line(usage, cfg)),
        ("Tickets", counts_line(board)),
        ("Needs you", f"{needs} (koi todo)" if needs else "none"),
        ("Broken", [plain(b.describe_fix()) for b in broken] or None),
        ("Warnings", warnings(cfg, store) or None),
    ])
    parts = [head]
    parts.append(section("Failed deploys", table(["TICKET", "ENVIRONMENT", "WHAT", "RETRY"],
                 [(deploy_jobs.TICKET, f["id"], plain(f["what"]), f["how"]) for f in deploys_failed], flex=2))
                 if deploys_failed else "")
    parts.append(section("Failed tool update", table(["TICKET", "ACTION", "WHAT", "RETRY"],
                 [(tool_update.TICKET, f["id"], plain(f["what"]), f["how"]) for f in tools_failed], flex=2))
                 if tools_failed else "")
    parts.append(section("Failed data fetches", table(["TICKET", "ACTION", "WHAT", "RETRY"],
                 [(remote_data_jobs.TICKET, f["id"], plain(f"{f['what']}; {f['why']}"), f["how"])
                  for f in fetches_failed], flex=2)) if fetches_failed else "")
    flight = in_flight(cfg, store, board, all_open)
    parts.append(section("Open tickets" if all_open else "In flight", flight) or
                 ("No tickets in flight (koi ls lists every open ticket)." if not all_open else "No open tickets."))
    parts.append(section("Recent", recent(store)))
    return "\n\n".join(p for p in parts if p)
