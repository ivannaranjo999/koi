"""`koi models`: what koi would pick now per role and size, then the learned scores (T-383)."""
from __future__ import annotations

from koi.textfmt import human, plain, section, table


def _pct(v) -> str:
    return "-" if v is None else f"{v * 100:.0f}%"


def render(rep: dict, all_rows: bool = False) -> str:
    rows, picks = rep["rows"], rep["picks"]
    if not rows:
        return "No data yet: model scores appear once agent runs have been judged."
    parts = [section("Picks now", table(
        ["ROLE", "SIZE", "RISK", "MODEL", "WHY"],
        [(p["role"], p["complexity"] or "-", p["risk"] or "-", p["model"],
          plain(p["reason"]).removesuffix(f" -> {p['model']}")) for p in picks],
        flex=4))]
    shown = rows if all_rows else [r for r in rows if r["judged"]]
    hidden = len(rows) - len(shown)
    parts.append(section("Scores" + (f" ({hidden} rows without judged runs hidden; -a shows them)" if hidden else ""),
                         table(["ROLE", "TOOL", "MODEL", "SIZE", "RISK", "JUDGED", "RUNS", "SUCCESS", "AVG COST",
                                "AVG TOKENS", "OUT OF TURNS"],
                               [(r["role"], r["tool"], r["model"], r["complexity"] or "-", r["risk"] or "-", r["judged"],
                                 r["total"], _pct(r["success_rate"]),
                                 "-" if r["avg_cost"] is None else f"${r['avg_cost']:.2f}",
                                 "-" if r["avg_tokens"] is None else human(r["avg_tokens"]), r.get("out_of_turns", 0))
                                for r in shown], right=range(5, 11))))
    return "\n\n".join(parts)
