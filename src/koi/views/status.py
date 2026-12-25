"""`koi status`: the look of docs/glance.md. In this order: state and counts, problems, usage, what runs, what needs
you, what comes next, how far the split ideas are, the open tickets by stage and the latest events. What slows koi stands once at the top."""
from __future__ import annotations

import datetime as dt
import textwrap

from koi import glance, needs, ops, pause as pause_mod, queue, queue_places, relogin, split_groups, textfmt, times
from koi.board import CLOSED
from koi.textfmt import plain
from koi.views import events, notes as notes_view, usage as usage_view

QUIET = ("backlog", "done", "split", "paused", "dropped")  # listed only while they run or are next, or with -a
PROBLEMS = ("deploy", "tools", "fetch")  # kinds of `needs` that are something broken, not a question
USAGE_CAUSES = ("week_pace", "session_pace", "usage_line")  # the usage bars show these
MAX_YOU, MAX_NEXT, MAX_RANKED = 3, 6, 2
_OPEN = {"in_progress": "building", "ready_to_merge": "merging", "needs_human": "you"}
_HOLD_WORD = {"question": "answer", "gate": "OK", "data": "data", "rule": "new rule?", "dropped": "decide"}


def _int(v):
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _flow(parts: list[str], sep: str, indent: str = "") -> str:
    """`parts` on one line, or on more where the terminal is too narrow for them."""
    lines, limit = [""], textfmt.width()
    for p in parts:
        if lines[-1].strip() and len(lines[-1] + sep + p) > limit:
            lines.append(indent + p)
        else:
            lines[-1] += (sep if lines[-1] else "") + p
    return "\n".join(lines)


def _bare(rows: list[tuple], **kw) -> str:
    """A table without its header line."""
    return textfmt.table([""] * len(rows[0]), rows, **kw).split("\n", 1)[1] if rows else ""


# ---------------------------------------------------------------- the top
def speed_of(cfg, snaps: list, gate_info, facts, paused: dict | None) -> dict:
    """`ops.speed_info` for the header. The agents that run come only from the queue snapshots (`snaps`, one per
    project), like the NOW rows. The supervisor's facts count used slots, which a command stage without AI takes too:
    they only choose the word that says why fewer agents run."""
    sp = facts if isinstance(facts, dict) else {}
    gi = gate_info if isinstance(gate_info, dict) else {}
    n = queue_places.agents(snaps)
    slots = next((v for v in (_int(sp.get("running")), _int(gi.get("running"))) if v is not None), n)
    info = ops.speed_info(gate_info, running=slots, mx=_int(sp.get("max")) or _int(gi.get("max")) or cfg.billing.max_parallel,
                          pause=paused, same_file=_int(sp.get("same_file")) or 0, uncapped=sp.get("uncapped"),
                          ready=_int(sp.get("ready")), held=sp.get("held"))
    word = info["word"]
    if n >= info["max"]:
        word = ""
    elif info["cause"] == "full":  # every slot is used, some by work without AI: name that work
        word = queue_places.work_text(snaps)
    return {"cause": info["cause"], "word": word, "running": n, "max": info["max"]}


def pause_word(p: dict | None, until: bool = True) -> str:
    if not p:
        return ""
    if p["by"] == "you":
        return "paused by you"
    tool = f"{pause_mod.tool_name(p['tool'])} " if p.get("tool") else ""
    at = times.localize(times.token(p.get("until"))) if until else ""
    return f"paused: {tool}{glance.cause_word(p['by'])}" + (f" until {at}" if at else "")


def fewer_word(alive: bool, paused: dict | None, info: dict, bars: list[dict]) -> str:
    """Why fewer agents run, for `koi status` and Telegram: "" when stopped, paused or a usage window already says so.
    A window with unknown usage (`?`) explains nothing."""
    shown = info["cause"] in USAGE_CAUSES and any(glance.window_state(w) in ("slow", "stop") for w in bars)
    return info["word"] if alive and not paused and not shown else ""


def header(name: str, alive: bool, paused: dict | None, info: dict, bars: list[dict], count: int) -> str:
    """`koi shop  ● running   agents ■□ 1/2   needs you 3`, and under it how to start or resume. The word after the
    agents says why fewer run, unless a usage bar says so."""
    uni = textfmt.symbols()
    state = ", ".join(x for x in ("" if alive else "stopped", pause_word(paused)) if x) or "running"
    agents = f"agents {glance.slots(info['running'] if alive else 0, info['max'], uni)}"
    if word := fewer_word(alive, paused, info, bars):
        agents += f" {word}"
    symbol = glance.symbol("on" if state == "running" else "off", uni)
    out = _flow([f"koi {name}".strip() + f"  {symbol} {state}", agents, f"needs you {count}"], "   ")
    if not alive:
        out += "\nstart it: koi up -d"
    if paused:
        out += "\ngo on: koi resume" + ("" if paused["by"] == "you" else " --force")
    return out


# ---------------------------------------------------------------- problems
def alerts(cfg, store) -> list[tuple[str, str, str]]:
    """(symbol, what is wrong, how to fix it) of the agent image and the last health scan."""
    out = []
    if cfg.runner.kind == "docker":
        from koi import lifecycle

        st = lifecycle.image_state(cfg.runner.image)
        if st["exists"] and (st["stale"] or st.get("label_missing")):
            out.append(("you", plain(lifecycle.STALE_IMAGE_TEXT if st["stale"] else lifecycle.STALE_LABEL_TEXT), ""))
    from koi import autoideas

    for a in autoideas.cached_alerts(store)[:5]:
        text, _, fix = plain(str(a["text"])).partition(" (fix: ")
        out.append(("failed" if a.get("severity") in ("error", "doctor") else "you",
                    textfmt.clip(text, max(40, textfmt.width() - 2)), fix.removesuffix(")")))
    return out


def broken_rows(broken) -> list[tuple[str, str, str]]:
    """Ticket files koi cannot use, as rows like those of `alerts`."""
    return [("failed", plain(b.describe()), plain(b.hint)) for b in broken]


def problems(broken, mine: list, warned: list[tuple[str, str, str]]) -> str:
    """One line each, with its command; the command gets its own line where both do not fit."""
    rows = [(s, text, f"fix: {fix}" if fix else "") for s, text, fix in broken_rows(broken)]
    rows += [("failed", plain(n.text), n.command) for n in mine if n.kind in PROBLEMS]
    rows += [(s, text, f"fix: {fix}" if fix else "") for s, text, fix in warned]
    limit, uni, out = textfmt.width(), textfmt.symbols(), []
    for symbol, text, fix in rows:
        lines = [f"{text}   {fix}"] if fix and len(text) + len(fix) + 5 <= limit else [text] + ([fix] if fix else [])
        wrapped = [x for ln in lines for x in textwrap.wrap(ln, limit - 2, break_long_words=False,
                                                            break_on_hyphens=False, replace_whitespace=False)]
        out += [f"{glance.symbol(symbol, uni) if i == 0 else ' '} {ln}" for i, ln in enumerate(wrapped)]
    return "\n".join(out)


# ---------------------------------------------------------------- usage
def _uses_claude(cfg) -> bool:
    from koi.image_tools import config_tools
    return cfg.billing.mode != "api" and "claude" in config_tools(cfg)


def bars_of(cfg, reading, facts) -> list[dict]:
    """The usage windows: as the running koi judged them, else from its last reading."""
    sp = facts if isinstance(facts, dict) else {}
    return list(sp.get("windows") or []) or usage_view.windows(reading, cfg)


def usage_bars(bars: list[dict]) -> str:
    if not bars:
        return "usage ?  koi has no reading yet: koi usage"
    return _bare(usage_view.status_rows(bars, dt.datetime.now(dt.timezone.utc), textfmt.symbols()), right=[2])


def spend_rows(cfg, store) -> list[tuple[str, float, float, str]]:
    """API billing: (period, used, cap, state) of today and this month, for `koi status` and Telegram."""
    from koi.budget import ApiBudget

    caps = (cfg.billing.per_day_usd, cfg.billing.per_month_usd)
    return [(name, used, cap, "stop" if used >= cap else "ok")
            for name, used, cap in zip(("today", "month"), ApiBudget(cfg, store).spent(), caps)]


def spend(cfg, store) -> str:
    """API billing: the money of today and this month against its caps."""
    uni = textfmt.symbols()
    return _bare([(name, usage_view.bar(used / cap * 100 if cap else 100, None, uni), state,
                   f"${used:.2f} of ${cap:.2f}") for name, used, cap, state in spend_rows(cfg, store)], right=[])


# ---------------------------------------------------------------- tickets
def _you(mine: list, titles: dict, wide: bool, uni: bool) -> list[tuple]:
    def word(n) -> str:
        if n.kind == "action":
            return textfmt.clip(plain(n.text), 26) if wide else f"do {n.id}"
        if n.kind == "hold":
            return "answer" if needs.wants_answer(n.raw["reason"]) else "decide"
        return _HOLD_WORD.get(n.kind, n.kind)

    asks = [n for n in mine if n.kind not in PROBLEMS]
    rows = [(n.ticket, titles.get(n.ticket) or plain(n.text), n.impact.brief, f"{glance.symbol('you', uni)} {word(n)}")
            for n in asks[:MAX_YOU]]
    return rows + ([("", f"+{len(asks) - MAX_YOU} more: koi todo", "", "")] if len(asks) > MAX_YOU else [])


def _next(rows: list, notes: dict, all_open: bool, held: str) -> tuple[list, int]:
    """The tickets of NEXT and how many are left out: the first in the queue, then one per reason to wait."""
    ranked = sorted((t for t in rows if notes.get(t.id) and notes[t.id].rank), key=lambda t: notes[t.id].rank)
    rest = [t for t in rows if t not in ranked]
    if all_open:
        return ranked + rest, 0
    seen, first, again = {held}, [], []
    for t in rest:
        word = notes[t.id].word if t.id in notes else ""
        (again if word in seen or not word else first).append(t)
        seen.add(word)
    picked = (ranked[:MAX_RANKED] + first + ranked[MAX_RANKED:] + again)[:MAX_NEXT]
    return picked, len(rows) - len(picked)


def _split(groups: list, uni: bool) -> list[tuple]:
    """One row per split idea: how far its parts are and which of them waits for you."""
    def asking(ids: list[str]) -> str:
        more = f" +{len(ids) - 1}" if len(ids) > 1 else ""
        return f"{glance.symbol('you', uni)} you: {ids[0]}{more}" if ids else "-"

    return [(g.parent.id, g.parent.title, g.text, asking(g.asking)) for g in groups]


def work(store, board, mine: list, alive: bool, all_open: bool = False, held: str = "") -> str:
    """The NOW, YOU, NEXT and SPLIT rows. `held`: the short word of the usage limit that keeps the next tickets waiting."""
    from koi.commands.tickets import _ls_rank

    snap, wide, uni = queue.load(store), textfmt.width() >= notes_view.WIDE, textfmt.symbols()
    tickets = board.tickets()
    notes = notes_view.of(snap, tickets, alive)
    rank = _ls_rank(board.statuses)
    tickets.sort(key=lambda t: (rank.get(t.status, len(rank)), t.priority, t.number))
    now = [t for t in tickets if t.id in notes and notes[t.id].symbol == "now"]
    asked = {n.ticket for n in mine}
    split = split_groups.open_groups(tickets)
    grouped = {g.parent.id for g in split}

    def waits(t) -> bool:
        if t in now or t.status in CLOSED or t.id in grouped or t.id in asked and t.status == "needs_human":
            return False
        return all_open or t.status not in QUIET or bool(t.id in notes and notes[t.id].rank)

    coming, more = _next([t for t in tickets if waits(t)], notes, all_open, held)

    def row(t) -> tuple:
        n = notes.get(t.id)
        text = f"{glance.symbol('waits', uni)} {held}" if n and n.rank and held else n.text(uni, wide) if n else "-"
        return t.id, t.title, notes_view.stage(t.status), text

    running = [row(t) for t in now]
    if alive:
        running += [("-", name, "-", notes_view.Note("now", "running").text(uni))
                    for name in queue_places.other_work(snap)]
    groups = [("NOW", running), ("YOU", _you(mine, {t.id: t.title for t in tickets}, wide, uni)),
              ("NEXT", [row(t) for t in coming] + ([("", f"+{more} more: koi ls", "", "")] if more else [])),
              ("SPLIT", _split(split, uni))]
    rows = [(label if i == 0 else "", *r) for label, group in groups for i, r in enumerate(group)]
    if not rows:
        return ""
    out = textfmt.table(["", "ID", "TITLE", "STAGE", "NOW"], rows, flex=2, shrink=[4], right=[])
    return out if wide else out.split("\n", 1)[1]


def counts(board) -> str:
    """`open 60: backlog 14 · planned 16 · ...`"""
    n: dict[str, int] = {}
    for t in board.tickets():
        if t.status not in CLOSED:
            n[t.status] = n.get(t.status, 0) + 1
    last = ("needs_human", "paused", "split")
    order = [s for s in board.statuses if s in n and s not in last] + sorted(
        s for s in n if s not in board.statuses and s not in last) + [s for s in last if s in n]
    if not order:
        return "no open tickets: koi idea \"...\""
    lead = f"open {sum(n.values())}: "
    parts = [f"{_OPEN.get(s, s.replace('_', ' '))} {n[s]}" for s in order]
    return _flow([lead + parts[0], *parts[1:]], " · " if textfmt.symbols() else ", ", " " * len(lead))


def recent(store, n: int = 5) -> str:
    rows = events.recent(store, n)
    return _bare([("RECENT" if i == 0 else "", *r) for i, r in enumerate(rows)], flex=3, right=[])


# ---------------------------------------------------------------- the screen
def _screen(parts: list[str]) -> str:
    return "\n\n".join(p for p in parts if p)


def sign_ins() -> list[str]:
    """One block per paired phone that waits for its sign-in code (this machine, not a project)."""
    return [textwrap.fill(f"{glance.symbol('you', textfmt.symbols())} {plain(r['text'])}", textfmt.width(),
                          subsequent_indent="  ") for r in relogin.pending()]


def _held(info: dict, alive: bool, paused: dict | None) -> str:
    """The word the next tickets wait for while a usage or spending limit is what slows koi."""
    if not alive or paused:
        return ""
    return {"api_cap": "spend cap", "unknown_usage": "usage"}.get(
        info["cause"], "usage" if info["cause"] in USAGE_CAUSES else "")


def render(cfg, store, board, alive: bool, all_open: bool = False, usage=None, gate_info=None, speed=None) -> str:
    """One project. `usage`: the last reading; `gate_info`, `speed`: the facts of the running koi."""
    return render_all([(cfg, store, board)], alive, all_open, usage, gate_info, speed)


def render_all(projects: list[tuple], alive: bool, all_open: bool = False, reading=None, gate_info=None,
               facts=None, others: list | tuple = ()) -> str:
    """One or more projects (config, store, board). State, usage and what slows koi are shared: they stand once.
    `others`: the queue snapshots of the projects that are not shown; the header counts the agents of all."""
    many = len(projects) > 1
    mine = [needs.items(cfg, store, board.tickets()) for cfg, store, board in projects]
    pauses = [pause_mod.pause_state(store) for _, store, _ in projects]
    warned = [alerts(cfg, store) for cfg, store, _ in projects]
    paused = pause_mod.earliest(pauses)
    claude = next((cfg for cfg, _, _ in projects if _uses_claude(cfg)), None)
    bars = bars_of(claude, reading, facts) if claude else []
    info = speed_of(projects[0][0], [*(queue.load(s) for _, s, _ in projects), *others], gate_info, facts, paused)
    held = _held(info, alive, paused)
    # the same alert in several projects is about this machine: once, at the top
    common = [a for a in dict.fromkeys(a for w in warned for a in w) if many and sum(a in w for w in warned) > 1]
    top = [header("" if many else projects[0][0].name, alive, paused, info, bars, sum(map(len, mine)))]
    top += sign_ins()
    if many:
        top += [problems([], [], common), usage_bars(bars) if claude else ""]
    blocks = []
    for (cfg, store, board), own, p, w in zip(projects, mine, pauses, warned):
        block = [problems(board.broken(), own, [a for a in w if a not in common])]
        if many:
            state = f"  {glance.symbol('off', textfmt.symbols())} {pause_word(p, until=False)}" if p and not paused else ""
            top_line = f"PROJECT {cfg.name}{state}   needs you {len(own)}"
            block[0] = f"{top_line}\n{block[0]}".rstrip()
        elif claude:
            block.append(usage_bars(bars))
        if cfg.billing.mode == "api":
            block.append(spend(cfg, store))
        blocks += [*block, work(store, board, own, alive, all_open, "" if p else held), counts(board),
                   recent(store, 3 if many else 5)]
    return _screen(top + blocks)
