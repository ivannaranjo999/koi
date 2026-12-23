"""`koi models`: what koi would pick now per role and size, then the learned scores (T-383)."""
from __future__ import annotations

from koi.views import damage as damage_view
from koi.textfmt import human, plain, section, table


def _pct(v) -> str:
    return "-" if v is None else f"{v * 100:.0f}%"


def _effort(rep: dict, all_rows: bool) -> list[str]:
    """Success, sent-back runs, cost and tokens per thinking effort level (T-393)."""
    shown = [r for r in rep["rows"] if all_rows or r["judged"]]
    if not shown:
        return []
    out = [section("Thinking effort (last 90 days)", table(
        ["ROLE", "SIZE", "RISK", "MODEL", "EFFORT", "JUDGED", "RUNS", "SUCCESS", "SENT BACK", "AVG COST", "AVG TOKENS"],
        [(r["role"], r["size"] or "-", r["risk"], r["model"], r["effort"], r["judged"], r["total"],
          _pct(r["success_rate"]), r["sent_back"], "-" if r["avg_cost"] is None else f"${r['avg_cost']:.2f}",
          "-" if r["avg_tokens"] is None else human(r["avg_tokens"])) for r in shown], right=range(5, 11)))]
    if rep["suggestions"]:
        out.append(section("Suggested effort changes", "\n".join(
            f"{s['reason']}\n  koi config set {s['key']} {s['value']}" for s in rep["suggestions"])))
    return out


def render(rep: dict, all_rows: bool = False) -> str:
    rows, picks = rep["rows"], rep["picks"]
    damage = damage_view.sections(rep["damage"], all_rows, tickets=False) if rep.get("damage") else []
    if not rows:
        return "\n\n".join(["No data yet: model scores appear once agent runs have been judged.", *damage])
    parts = [section("Picks now", table(
        ["ROLE", "SIZE", "RISK", "MODEL", "EFFORT", "WHY"],
        [(p["role"], p["complexity"] or "-", p["risk"] or "-", p["model"], p["effort"] or "-",
          plain(p["reason"]).removesuffix(f" -> {p['model']}")) for p in picks],
        flex=5))]
    shown = rows if all_rows else [r for r in rows if r["judged"]]
    hidden = len(rows) - len(shown)
    parts.append(section("Scores" + (f" ({hidden} rows without judged runs hidden; -a shows them)" if hidden else ""),
                         table(["ROLE", "TOOL", "MODEL", "SIZE", "RISK", "JUDGED", "RUNS", "SUCCESS", "DAMAGE", "AVG COST",
                                "AVG TOKENS", "OUT OF TURNS"],
                               [(r["role"], r["tool"], r["model"], r["complexity"] or "-", r["risk"] or "-", r["judged"],
                                 r["total"], _pct(r["success_rate"]), _pct(r.get("damage")),
                                 "-" if r["avg_cost"] is None else f"${r['avg_cost']:.2f}",
                                 "-" if r["avg_tokens"] is None else human(r["avg_tokens"]), r.get("out_of_turns", 0))
                                for r in shown], right=range(5, 12))))
    parts += _effort(rep["effort"], all_rows)
    return "\n\n".join(parts + damage)
