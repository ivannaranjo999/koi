"""`koi get models`: the picks in short; every table with `--all` (docs/glance.md)."""
from __future__ import annotations

import textwrap

from koi import build_compare, glance, textfmt
from koi.views import damage as damage_view
from koi.textfmt import human, plain, section, table

WIDE = 100  # from this width the short view draws score bars and costs


def _pct(v) -> str:
    return "-" if v is None else f"{v * 100:.0f}%"


def _table(heads: list[str], short: list[str], rows: list[tuple], ids: int, right) -> str:
    """One of the long tables. On a narrow terminal the first `ids` columns (what the row is about) share one
    wrapping column and the headers are `short`, so whole words and every value still fit."""
    if textfmt.width() >= WIDE:
        return table(heads, rows, right=right)
    merged = [(" ".join(str(c) for c in r[:ids] if c != "-"), *r[ids:]) for r in rows]
    return table(["FOR", *short], merged, right=[i - ids + 1 for i in right], wrap=[0])


def _suggestions(rep: dict) -> str:
    return section("Suggested effort changes", "\n".join(
        f"{textwrap.fill(s['reason'], textfmt.width())}\n  koi config set {s['key']} {s['value']}" for s in rep["suggestions"]))


def _why(reason: str) -> str:
    """The stored reason of a pick as a short word."""
    for mark, word in (("learned:", "learned"), ("fixed by", "fixed"), ("quality_bias", "quality bias"),
                       ("learning is off", "learning off"), ("learning off", "learning off"),
                       ("too few samples", "too few runs"), ("ran out of turns", "out of turns")):
        if mark in reason:
            return word
    return "default"


def _short(rep: dict) -> str:
    """One line per pick: model, effort, why, and how often that model did well."""
    scores = {(r["tool"], r["role"], r["complexity"], r["risk"], r["model"]): r for r in rep["rows"]}
    wide = textfmt.width() >= WIDE
    tools = len({p["tool"] for p in rep["picks"]}) > 1
    body = []
    for p in rep["picks"]:
        s = scores.get((p["tool"], p["role"], p["complexity"], p["risk"], p["model"]), {})
        rate = s.get("success_rate")
        ok = _pct(rate)
        if wide and rate is not None:
            ok = f"{glance.bar(rate * 100, unicode=textfmt.symbols()).rstrip()} {ok:>4}"
        model = p["model"] if p["model"] == p["default"] else f"{p['model']}, not {p['default']}"
        size = " ".join(x for x in (p["complexity"], p["risk"] if p["risk"] == "sensitive" else "") if x) or "-"
        line = [p["role"], size, model, p["effort"] or "-", _why(p["reason"]), ok, s.get("judged", 0)]
        if wide:
            line.append("-" if s.get("avg_cost") is None else f"${s['avg_cost']:.2f}")
        body.append([p["tool"], *line] if tools else line)
    heads = ["ROLE", "SIZE", "PICKS", "EFFORT", "WHY", "OK", "RUNS"] + (["AVG COST"] if wide else [])
    heads = ["TOOL", *heads] if tools else heads
    right = [i for i, h in enumerate(heads) if h in ("RUNS", "AVG COST")]
    return section("Picks now", table(heads, body, right=right))


def _effort(rep: dict, all_rows: bool) -> list[str]:
    """Success, sent-back runs, cost and tokens per thinking effort level (T-393)."""
    shown = [r for r in rep["rows"] if all_rows or r["judged"]]
    if not shown:
        return []
    out = [section("Thinking effort (last 90 days)", _table(
        ["ROLE", "SIZE", "RISK", "MODEL", "EFFORT", "JUDGED", "RUNS", "SUCCESS", "SENT BACK", "AVG COST", "AVG TOKENS"],
        ["JUDGED", "RUNS", "OK", "BACK", "COST", "TOKENS"],
        [(r["role"], r["size"] or "-", r["risk"], r["model"], r["effort"], r["judged"], r["total"],
          _pct(r["success_rate"]), r["sent_back"], "-" if r["avg_cost"] is None else f"${r['avg_cost']:.2f}",
          "-" if r["avg_tokens"] is None else human(r["avg_tokens"])) for r in shown], 5, range(5, 11)))]
    if rep["suggestions"]:
        out.append(_suggestions(rep))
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
    body = _table(["ROLE", "TOOL", "SIZE", "RISK", "BEFORE", "AFTER", "$/RUN BEFORE", "$/RUN AFTER", "RUNS/WEEK", "EST. $/WEEK"],
                  ["BEFORE", "AFTER", "$ WAS", "$ NOW", "/WEEK", "$/WEEK"],
                  [(r["role"], r["tool"], r["complexity"], r["risk"], r["before"], r["after"], _usd(r["cost_before"]),
                   _usd(r["cost_after"]), f"{r['runs_per_week']:.1f}",
                   ("~" if r["approx"] and r["week_delta"] is not None else "") + _usd(r["week_delta"], sign=True))
                  for r in rep["rows"]], 4, range(6, 10))
    notes = [f"Expected change: {_usd(rep['total_week_delta'], sign=True)} per week, compared with quality_bias cost "
             f"(runs of the last {rep['days']} days)."]
    if any(r["approx"] for r in rep["rows"]):
        notes.append("~ uses the model's runs of other sizes: none of this size yet.")
    if rep["total_week_delta"] is None:
        notes.append("unknown: a model has no run with a cost for that role yet.")
    return section(title, "\n".join([body, *(textwrap.fill(n, textfmt.width()) for n in notes)]))


def _build_result(b: dict) -> str:
    """The sentence of `koi.build_compare`, its command on a line of its own so that it can be copied."""
    text = textwrap.fill(b["result"], textfmt.width())
    return f"{text}\n  {b['command']}" if b["command"] else text


def _builds(rep: dict) -> list[str]:
    """Per tool: medium builds by the model that started them, cost of the whole ticket (T-582)."""
    out = []
    for b in rep.get("builds") or []:
        groups = b["groups"]

        def row(label: str, cell) -> tuple:
            return (label, *(cell(g) for g in groups))

        def late(key: str):
            return lambda g: "unknown" if g[key] is None else (
                f"{g[key]} ({g[key] / g['merged']:.2f})" if g["merged"] else "-")

        def usd(key: str):
            return lambda g: _usd(g[key]) if g["merged"] else "-"

        period = f"since {textfmt.when(b['since'], date_only=True)}" if b["explored"] else f"in the last {build_compare.DAYS} days"
        body = table(["STARTED ON", *(g["model"].upper() for g in groups)], [
            row("Merged tickets", lambda g: g["merged"]),
            row("Not merged yet", lambda g: g["open"]),
            row("Dropped", lambda g: g["dropped"]),
            row("Accepted at the first check", lambda g: _pct(g["accepted_first"])),
            row("Builder runs per ticket", lambda g: "-" if g["runs_per_ticket"] is None else f"{g['runs_per_ticket']:.1f}"),
            row("Cost per ticket, all runs", usd("avg_cost")),
            row("Reverts (per ticket)", late("reverts")),
            row("Later bugs (per ticket)", late("bugs")),
            row("Cost of those bugs per ticket", usd("avg_bug_cost")),
            row("Total per ticket", usd("avg_total"))], right=[1, 2])
        out.append(section(f"Medium builds with {b['tool']} (first built {period})",
                           f"{body}\n\n{_build_result(b)}"))
    return out


def escalated(rows: list[dict], period: str) -> str:
    """The newest escalated run per role with its stored reason (koi.escalation.latest)."""
    return section(f"Newest escalated run per role ({period})", table(
        ["ROLE", "TICKET", "RUN", "WHY"], [(r["role"], r["ticket"], r["run"], plain(r["reason"])) for r in rows],
        right=[2], wrap=[3])) if rows else ""


def render(rep: dict, all_rows: bool = False, hint: str = "koi get models -a") -> str:
    """`hint`: the command that shows the rest, named at the end of the short view."""
    if not all_rows:
        parts = [_short(rep)] if rep["picks"] else [
            "No data yet: model scores appear once agent runs have been judged."]
        if rep["effort"]["suggestions"]:
            parts.append(_suggestions(rep["effort"]))
        parts += [_build_result(b) for b in rep.get("builds") or [] if b["enough"]]
        parts.append(f"Scores, effort, damage and reasons: {hint}")
        return "\n\n".join(parts)
    rows, picks = rep["rows"], rep["picks"]
    damage = damage_view.sections(rep["damage"], all_rows, tickets=False) if rep.get("damage") else []
    if not rows:
        return "\n\n".join(["No data yet: model scores appear once agent runs have been judged.", *_builds(rep), *damage])
    parts = [section("Picks now", table(
        ["ROLE", "SIZE", "RISK", "MODEL", "EFFORT", "WHY"],
        [(p["role"], p["complexity"] or "-", p["risk"] or "-", p["model"], p["effort"] or "-",
          plain(p["reason"]).removesuffix(f" -> {p['model']}")) for p in picks],
        flex=5))]
    if rep.get("quality_bias"):
        parts.append(_quality_bias(rep["quality_bias"]))
    parts.append(section("Scores", _table(
        ["ROLE", "TOOL", "MODEL", "SIZE", "RISK", "JUDGED", "RUNS", "SUCCESS", "DAMAGE", "AVG COST", "AVG TOKENS",
         "OUT OF TURNS"], ["JUDGED", "RUNS", "OK", "DMG", "COST", "TOKENS", "OOT"],
        [(r["role"], r["tool"], r["model"], r["complexity"] or "-", r["risk"] or "-", r["judged"], r["total"],
          _pct(r["success_rate"]), _pct(r.get("damage")),
          "-" if r["avg_cost"] is None else f"${r['avg_cost']:.2f}",
          "-" if r["avg_tokens"] is None else human(r["avg_tokens"]), r.get("out_of_turns", 0)) for r in rows],
        5, range(5, 12))))
    parts += _effort(rep["effort"], all_rows) + _builds(rep)
    return "\n\n".join(parts + damage)
