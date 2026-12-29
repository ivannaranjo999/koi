"""The damage tables of `koi get cost` (per ticket and per model) and `koi get models` (per model), T-390."""
from __future__ import annotations

from koi.textfmt import section, table, width

TOP = 10


def _n(v) -> str:
    return "n/a" if v is None else str(v)


def sections(rep: dict, all_rows: bool = False, tickets: bool = True) -> list[str]:
    """[] when no coding run was measured and nothing was reverted or blamed yet."""
    out = []
    rows = rep["tickets"]
    if tickets and rows:
        shown = rows if all_rows else rows[:TOP]
        more = f" ({len(rows) - len(shown)} more; -a shows them)" if len(rows) > len(shown) else ""
        out.append(section(f"Damage by ticket, worst first{more}", table(
            ["TICKET", "MODEL", "REVERTS", "LATER BUGS", "LINES OUTSIDE PLAN", "DELETED TESTS", "SENT BACK"],
            [(t["ticket"], t["model"] or "-", _n(t["reverts"]), ", ".join(t["bugs"]) or "0", _n(t["outside_lines"]),
              t["deleted_tests"], t["sent_back"]) for t in shown], right=[2, 4, 5, 6])))
    if rep["models"]:
        heads = ["MODEL", "TICKETS", "REVERTS", "LATER BUGS", "LINES OUTSIDE PLAN", "DELETED TESTS", "SENT BACK"]
        if width() < 100:
            heads[3:6] = ["BUGS", "OUTSIDE", "DEL TESTS"]
        out.append(section("Damage by model", table(
            heads,
            [(k, m["tickets"], _n(m["reverts"]), m["bugs"], m["outside_lines"], m["deleted_tests"], m["sent_back"])
             for k, m in rep["models"].items()], right=range(1, 7))))
    return out
