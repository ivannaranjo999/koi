"""Telegram's `/status` and `/usage`: short lines, the fact first, then the number (docs/glance-more.md, T-492).

A phone uses a proportional font: no columns and no bars, the number carries the meaning. The whole text of a ticket
or a wait stays in `/show` and `/why`. The digest uses the same header and line helpers. The rules for state, speed
and usage words are those of `koi status` (`views.status`), looked up at call time."""
from __future__ import annotations

import datetime as dt

from koi import glance, needs, pause as pause_mod, queue, queue_places, times
from koi.board import CLOSED
from koi.textfmt import clip, plain
from koi.views import notes as notes_view, status as status_view, usage as usage_view

LINE = 60  # characters; titles and commands may be cut or run over
MAX_ROWS = 5  # rows of one list, then "+N more"


def mark(name: str, unicode: bool = True) -> str:
    return glance.symbol(name, unicode)


def flow(parts: list[str], unicode: bool = True) -> list[str]:
    """`a · b · c` in lines of at most LINE characters; a part is never cut."""
    sep, lines = " · " if unicode else ", ", []
    for p in parts:
        if lines and len(lines[-1] + sep + p) <= LINE:
            lines[-1] += sep + p
        else:
            lines.append(p)
    return lines


def capped(rows: list[list[str]], where: str = "", cap: int = MAX_ROWS) -> list[str]:
    """The lines of the first `cap` rows, then how many rows are left out and where they are."""
    out = [line for row in rows[:cap] for line in row]
    if len(rows) > cap:
        out.append(f"+{len(rows) - cap} more" + (f": {where}" if where else ""))
    return out


def header(name: str, alive: bool, paused: dict | None, running: int, maximum: int, count: int,
           unicode: bool = True) -> list[str]:
    """`koi shop  ● running 1/2   needs you 3`; a pause takes the place of `running` and may need a second line."""
    state = ", ".join(x for x in ("" if alive else "stopped", status_view.pause_word(paused)) if x)
    symbol = mark("off" if state else "on", unicode)
    top = f"koi {name}  {symbol} {state or 'running'} {running if alive else 0}/{maximum}"
    need = f"needs you {count}"
    return [f"{top}   {need}"] if len(top) + len(need) + 3 <= LINE else [top, need]


def usage_lines(bars: list[dict], now: dt.datetime | None = None, unicode: bool = True) -> list[str]:
    """One line per window: `session 36% · slow · resets 04:09`."""
    rows = usage_view.status_rows(bars, now or dt.datetime.now(dt.timezone.utc), unicode)
    return [flow([f"{name} {bar.split()[-1]}", state, resets], unicode)[0] for name, bar, _, state, resets in rows]


def usage_text(u, cfg=None) -> str:
    """The answer to `/usage`."""
    if not u:
        return "Could not read subscription usage (API key login, or the /usage format changed)."
    return "\n".join(usage_lines(usage_view.windows(u, cfg))) or "No limits reported."


def _spend(cfg, store) -> list[str]:
    from koi.budget import ApiBudget

    b = cfg.billing
    return [f"{name} ${used:.2f} of ${cap:.2f} · {'stop' if used >= cap else 'ok'}"
            for name, used, cap in zip(("today", "month"), ApiBudget(cfg, store).spent(),
                                       (b.per_day_usd, b.per_month_usd))]


def _problems(cfg, store, board, mine: list) -> list[str]:
    out = [f"{mark('failed')} {clip(plain(b.describe()), LINE - 2)}\n→ {plain(b.hint)}" for b in board.broken()]
    for symbol, text, fix in status_view.alerts(cfg, store):
        out.append(f"{mark(symbol)} {clip(text, LINE - 2)}" + (f"\n→ {fix}" if fix else ""))
    return out


def _needs(mine: list) -> list[str]:
    rows = []
    for n in mine:
        who = " ".join(x for x in (n.ticket, n.id) if x)
        head = f"{mark('you')} {who} "
        lines = [head + clip(times.localize(plain(n.text)), LINE - len(head)), f"→ {n.chat or n.command}"]
        if n.impact.brief != "blocks itself":
            lines.append("  " + clip(n.impact.text, LINE - 2))
        rows.append(lines)
    return capped(rows, "koi todo")


def _work(tickets: list, snap, alive: bool, asked: set, held: str, paused: bool) -> list[str]:
    """What runs, then what waits as one line per short word with its count."""
    notes = notes_view.of(snap, tickets, alive)
    running, waits = [], {}
    for t in tickets:
        n = notes.get(t.id)
        if n and n.symbol == "now":
            head = f"{mark('now')} {t.id} {n.who or n.word} · "
            running.append([head + clip(t.title, max(20, LINE - len(head)))])
            continue
        if not n or t.status in CLOSED or n.symbol == "off" or t.id in asked and n.symbol == "you":
            continue
        if t.status in status_view.QUIET and not n.rank:
            continue
        word = ("held" if paused else held or "next in line") if n.rank else n.word
        if not (paused and word == "paused"):  # the header says it
            waits.setdefault(word, []).append(t.id)
    if alive:
        running += [[f"{mark('now')} {name}"] for name in queue_places.other_work(snap)]
    groups = [[f"{mark('waits')} {word} {len(ids)}"] for word, ids in
              sorted(waits.items(), key=lambda kv: -len(kv[1]))]
    return capped(running, "koi ls") + (["waiting:", *capped(groups, "koi ls --queue")] if groups else [])


def status_text(cfg, store, board, running: bool, usage=None, gate_info=None, speed=None) -> str:
    """The answer to `/status`. `usage`: the last reading; `gate_info`, `speed`: the facts of the running koi."""
    tickets = board.tickets()
    snap, mine = queue.load(store), needs.items(cfg, store, tickets)
    paused = pause_mod.pause_state(store)
    claude = status_view._uses_claude(cfg)
    bars = status_view.bars_of(cfg, usage, speed) if claude else []
    info = status_view.speed_of(cfg, [snap], gate_info, speed, paused)
    out = header(cfg.name, running, paused, info["running"], info["max"], len(mine))
    shown = info["cause"] in status_view.USAGE_CAUSES and any(glance.window_state(w) != "ok" for w in bars)
    if running and not paused and info["word"] and not shown and info["cause"] != "no_work":
        out.append(f"fewer agents: {info['word']}")
    if paused and paused["by"] == "you":
        out.append("→ /resume")
    out += _problems(cfg, store, board, mine)
    if claude:
        out += usage_lines(bars) or ["usage ? · no reading yet"]
    if cfg.billing.mode == "api":
        out += _spend(cfg, store)
    ids = lambda t: (t.priority, t.number)  # noqa: E731
    held = status_view._held(info, running, paused)
    work = _work(sorted(tickets, key=ids), snap, running, {n.ticket for n in mine}, held, bool(paused))
    out += work
    out += _needs(mine)
    open_count = sum(t.status not in CLOSED for t in tickets)
    out.append(f"open tickets {open_count}" if open_count else 'no open tickets: /goal <text>')
    return times.localize("\n".join(out))
