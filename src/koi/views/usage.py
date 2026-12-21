"""`koi usage`: the subscription windows as a table (WINDOW USED RESETS ELAPSED PACE); `--full` adds Claude's text."""
from __future__ import annotations

import datetime as dt

from koi.textfmt import plain, table, when


def render(u, cfg=None, full: bool = False, now: dt.datetime | None = None) -> str:
    if not u:
        return "Could not read subscription usage (API key login, or the /usage format changed)."
    from koi.budget import WEEK_SECONDS

    now = now or dt.datetime.now(dt.timezone.utc)
    rows = []
    for name, w, span in ([("session", u.session, 5 * 3600)] if u.session else []) + \
            [("week" if i == 0 else f"week {i + 1}", w, WEEK_SECONDS) for i, w in enumerate(u.weeks)]:
        elapsed = pace = "-"
        if w.resets is not None and 0 < (left := (w.resets - now).total_seconds()) <= (w.span_s or span):
            e = (1 - left / (w.span_s or span)) * 100
            elapsed, pace = f"{e:.0f}%", f"{w.pct - e:+.0f}"
        rows.append((name, f"{w.pct:.0f}%", when(w.resets) if w.resets else "unknown", elapsed, pace))
    out = table(["WINDOW", "USED", "RESETS", "ELAPSED", "PACE"], rows, right=[1, 3, 4]) if rows else "No limits reported."
    if cfg is not None and u.weeks:
        out += (f"\n\nPACE is used minus elapsed. koi slows down above +{cfg.billing.pace_week_slow * 100:.0f} "
                f"(billing.pace_week_slow).")
    if full and u.raw:
        out += "\n\n" + plain(u.raw.strip())
    return out
