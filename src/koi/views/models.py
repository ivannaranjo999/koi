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


def _usd(v, sign: bool = False) -> str:
    if v is None:
        return "unknown"
    return f"{'-' if v < 0 else '+' if sign else ''}${abs(v):.2f}"


def _quality_bias(rep: dict) -> str:
    """The setting and what it is expected to cost compared with `quality_bias: cost` (T-388)."""
    title = f"Quality bias: {rep['bias']} (models.quality_bias)"
    if rep["bias"] == "cost":
        return section(title, "quality_bias is cost: cheapest good-enough models (no change)")
    if not rep["rows"]:
        return section(title, f"No cost change: no run of the last {rep['days']} days would use another model with "
                              "quality_bias cost.")
    body = table(["ROLE", "TOOL", "SIZE", "RISK", "BEFORE", "AFTER", "$/RUN BEFORE", "$/RUN AFTER", "RUNS/WEEK", "EST. $/WEEK"],
                 [(r["role"], r["tool"], r["complexity"], r["risk"], r["before"], r["after"], _usd(r["cost_before"]),
                   _usd(r["cost_after"]), f"{r['runs_per_week']:.1f}",
                   ("~" if r["approx"] and r["week_delta"] is not None else "") + _usd(r["week_delta"], sign=True))
                  for r in rep["rows"]], right=range(6, 10))
    notes = [f"Expected change: {_usd(rep['total_week_delta'], sign=True)} per week, compared with quality_bias cost "
             f"(runs of the last {rep['days']} days)."]
    if any(r["approx"] for r in rep["rows"]):
        notes.append("~ uses the model's runs of other sizes: none of this size yet.")
    if rep["total_week_delta"] is None:
        notes.append("unknown: a model has no run with a cost for that role yet.")
    return section(title, "\n".join([body, *notes]))


def escalated(rows: list[dict], period: str) -> str:
    """The newest escalated run per role with its stored reason (koi.escalation.latest)."""
    return section(f"Newest escalated run per role ({period})", table(
        ["ROLE", "TICKET", "RUN", "WHY"], [(r["role"], r["ticket"], r["run"], plain(r["reason"])) for r in rows],
        right=[2], wrap=[3])) if rows else ""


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
    if rep.get("quality_bias"):
        parts.append(_quality_bias(rep["quality_bias"]))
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
