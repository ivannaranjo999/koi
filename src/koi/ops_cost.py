"""The cost and usage texts: `koi cost` with its tables (tickets, brain tokens, conflicts) and Telegram's `/usage`.

Every function returns plain text and never prints. `ops.py` re-exports every name; callers use `ops`."""

from __future__ import annotations

import datetime as dt

from koi import mcp_report
from koi.board import Board
from koi.store import Store

PERIODS = ("today", "week", "month")


def brain_token_lines(store: Store, since_iso: str) -> list[str]:
    """Average tokens per run with and without the brain, per role. Roles missing either side are left out."""
    by_role: dict[str, dict[int, tuple[int, float]]] = {}
    for r in store.tokens_by_brain(since_iso):
        by_role.setdefault(r["role"], {})[int(r["brain"])] = (int(r["runs"]), float(r["avg_tokens"] or 0))
    rows = []
    for role, sides in by_role.items():
        if 0 not in sides or 1 not in sides:
            continue
        (n_no, avg_no), (n_yes, avg_yes) = sides[0], sides[1]
        diff = f"{(avg_yes - avg_no) / avg_no * 100:+.0f}%" if avg_no else "n/a"
        rows.append(f"  {role:<10} with brain {avg_yes:>10,.0f} (runs={n_yes})  "
                    f"without {avg_no:>10,.0f} (runs={n_no})  {diff}")
    if not rows:
        return []
    return ["Tokens per run (avg, input + cache read + output), with brain / without brain:"] + rows


def _usd(v: float) -> str:
    return f"${v:.2f}"


def ticket_cost_lines(store: Store, since_iso: str) -> list[str]:
    """`koi cost` tables: cost per ticket (highest first) and the 5 most expensive runs.
    Turns and cached tokens are `-` when not recorded (runs from before they were stored, or zero)."""
    tickets = store.cost_by_ticket(since_iso)
    if not tickets:
        return []
    lines = [f"Cost per ticket ({len(tickets)} ticket(s), highest first):",
             f"  {'ticket':<10} {'runs':>5} {'cost':>9}"]
    lines += [f"  {r['ticket_id']:<10} {r['runs']:>5} {_usd(r['cost']):>9}" for r in tickets]
    runs = store.top_runs(since_iso, 5)
    if runs:
        lines += ["", f"Most expensive runs (top {len(runs)}):",
                  f"  {'run':>5} {'ticket':<10} {'role':<10} {'model':<8} {'turns':>6} {'cached tokens':>14} {'cost':>9}"]
        for r in runs:
            turns = str(r["turns"]) if r["turns"] else "-"
            cached = f"{r['cache_read']:,}" if r["cache_read"] else "-"
            lines.append(f"  {r['id']:>5} {r['ticket_id']:<10} {r['role']:<10} {r['model'] or '-':<8} "
                         f"{turns:>6} {cached:>14} {_usd(r['cost']):>9}")
    return [""] + lines


def period_start(period: str) -> dt.datetime:
    now = dt.datetime.now(dt.timezone.utc)
    starts = {"today": now.replace(hour=0, minute=0, second=0, microsecond=0),
              "week": now - dt.timedelta(days=7),
              "month": now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)}
    if period not in starts:
        raise ValueError(f"unknown period {period!r}; use one of {', '.join(PERIODS)}")
    return starts[period]


def cost_text(cfg, store: Store, board: Board, period: str = "month") -> str:
    since = period_start(period)
    rows = store.cost_by_role(since.isoformat())
    total = sum(r["cost"] or 0 for r in rows)
    lines = [f"Cost since {since.astimezone():%Y-%m-%d %H:%M} (API-equivalent on subscriptions): ${total:.2f}"]
    for r in rows:
        lines.append(f"  {r['role']:<10} runs={r['runs']:<4} ${r['cost'] or 0:7.2f}  "
                     f"in={r['input'] or 0:>9} out={r['output'] or 0:>8}")
    lines += brain_token_lines(store, since.isoformat())
    lines += ticket_cost_lines(store, since.isoformat())
    lines += mcp_report.cost_lines(store, since.isoformat())
    done = [t for t in board.tickets() if t.status == "done"]
    if done:
        per = [store.cost_for_ticket(t.id) for t in done]
        lines.append(f"Average per finished ticket: ${sum(per) / len(per):.2f} over {len(done)} ticket(s)")
    lines += conflict_lines(store, since.isoformat())
    return "\n".join(lines)


CONFLICT_KINDS = ("none", "auto", "resolver", "programmer")


def conflict_totals(store: Store, since_iso: str | None = None) -> dict[str, dict]:
    """{kind: {"count": n, "cost": usd}} for every conflict kind (zeros included)."""
    tot = {k: {"count": 0, "cost": 0.0} for k in CONFLICT_KINDS}
    for r in store.resolutions(since_iso):
        tot[r["kind"]]["count"] += 1
        tot[r["kind"]]["cost"] += r["cost"]
    return tot


def conflict_lines(store: Store, since_iso: str) -> list[str]:
    """The "Merge conflicts" section of `koi cost`; empty when there was no merge in the period."""
    tot = conflict_totals(store, since_iso)
    if not any(v["count"] for v in tot.values()):
        return []
    return ["Merge conflicts (by how the merge was resolved):"] + [
        f"  {k:<10} merges={v['count']:<4} ${v['cost']:7.2f}" for k, v in tot.items()]


def usage_text(*args, **kwargs) -> str:
    """Telegram's `/usage`: `views.chat.usage_text`."""
    from koi.views import chat

    return chat.usage_text(*args, **kwargs)
