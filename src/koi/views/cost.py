"""`koi cost` and `koi cost --overhead` as tables (T-383). The top 10 rows by default, `-a` for all."""
from __future__ import annotations

from koi.textfmt import human, kv, section, table, usd, when

TOP = 10


def _more(n: int, shown: int, flag: str = "-a") -> str:
    return f"({n - shown} more; {flag} shows all)" if n > shown else ""


def data(cfg, store, board, period: str) -> dict:
    from koi import mcp_report, ops

    since = ops.period_start(period)
    iso = since.isoformat()
    roles = [dict(r) for r in store.cost_by_role(iso)]
    brain = {}
    for r in store.tokens_by_brain(iso):
        brain.setdefault(r["role"], {})["with" if int(r["brain"]) else "without"] = float(r["avg_tokens"] or 0)
    done = [t for t in board.tickets() if t.status == "done"]
    per = [store.cost_for_ticket(t.id) for t in done]
    return {"period": period, "since": iso, "total": sum(r["cost"] or 0 for r in roles), "roles": roles,
            "brain": brain, "tickets": [dict(r) for r in store.cost_by_ticket(iso)],
            "runs": [dict(r) for r in store.top_runs(iso, 5)],
            "avg_done": (sum(per) / len(per)) if per else None, "done": len(done),
            "merges": ops.conflict_totals(store, iso), "mcp": mcp_report.report(store, iso)}


def render(d: dict, all_rows: bool = False) -> str:
    head = kv([("Since", when(d["since"])),
               ("Total", f"{usd(d['total'])} (API-equivalent on a subscription)"),
               ("Per ticket", f"{usd(d['avg_done'])} average over {d['done']} done ticket(s)" if d["avg_done"] is not None else None)])
    parts = [head]
    if d["roles"]:
        rows = []
        for r in d["roles"]:
            b = d["brain"].get(r["role"], {})
            eff = (f"{(b['with'] - b['without']) / b['without'] * 100:+.0f}%"
                   if b.get("with") and b.get("without") else "-")
            rows.append((r["role"], r["runs"], usd(r["cost"]), human(r["input"] or 0), human(r["output"] or 0), eff))
        parts.append(section("By role (BRAIN: tokens per run with the brain vs without)",
                             table(["ROLE", "RUNS", "COST", "INPUT", "OUTPUT", "BRAIN"], rows)))
    t = d["tickets"]
    if t:
        shown = t if all_rows else t[:TOP]
        parts.append(section(f"Tickets, most expensive first {_more(len(t), len(shown))}".strip(),
                             table(["TICKET", "RUNS", "COST"], [(r["ticket_id"], r["runs"], usd(r["cost"])) for r in shown])))
    if d["runs"]:
        parts.append(section("Most expensive runs", table(
            ["RUN", "TICKET", "ROLE", "MODEL", "TURNS", "CACHED", "COST"],
            [(r["id"], r["ticket_id"], r["role"], r["model"] or "-", r["turns"] or "-",
              human(r["cache_read"]) if r["cache_read"] else "-", usd(r["cost"])) for r in d["runs"]])))
    m = d["merges"]
    if any(v["count"] for v in m.values()):
        parts.append(section("Merges, by how conflicts were resolved",
                             table(["RESOLVED BY", "MERGES", "COST"], [(k, v["count"], usd(v["cost"])) for k, v in m.items()])))
    mc = d["mcp"]
    if mc.get("servers"):
        tt = mc["totals"]
        parts.append(section(f"MCP, estimated: {tt['calls']} calls, {tt['errors']} errors, {human(tt['est_tokens'])} tokens, "
                             f"{usd(tt['est_usd'])}", table(["TICKET", "TOKENS", "COST"],
                                                            [(x["ticket_id"], human(x["est_tokens"]), usd(x["est_usd"]))
                                                             for x in mc["tickets"][:5]])))
    return "\n\n".join(p for p in parts if p)


def overhead(rep: dict, all_rows: bool = False) -> str:
    from koi import pipeline_compare
    from koi.overhead import _na

    parts = []
    st = sorted(rep["stages"], key=lambda s: -s["cost"])
    if st:
        shown = st if all_rows else st[:TOP]
        parts.append(section(
            f"Stages, most expensive first {_more(len(st), len(shown))}".strip(),
            table(["TICKET", "ROLE", "RUNS", "TOKENS", "CACHE", "TURNS", "EDIT AT", "COST"],
                  [(s["ticket"], s["role"], s["runs"], human(s["tokens"]),
                    _na(None if s["cache_share"] is None else round(s["cache_share"] * 100), "{}%"), s["turns"],
                    "-" if s["turns_before_edit"] is None else f"{s['turns_before_edit']:.0f}", usd(s["cost"]))
                   for s in shown], right=[2, 3, 4, 5, 6, 7]))
            + "\nCACHE is the cache-read share of input; EDIT AT is the turn of the first edit.")
        parts.append(section("Split vs unsplit (a split parent and its children count as one unit)", table(
            ["KIND", "UNITS", "TICKETS", "AVG COST", "AVG BOUNCES", "QUALITY"],
            [(k, g["units"], g["tickets"], _na(g["avg_cost"], "${:.2f}"), _na(g["avg_bounces"], "{:.1f}"),
              _na(g["quality"])) for k, g in ((k, rep["split"][k]) for k in ("split", "unsplit"))])))
    else:
        parts.append("No finished runs yet.")
    if rep.get("pipelines"):
        pc = pipeline_compare
        parts.append(section(pc.TITLE, table(pc.HEADERS, pc.table_rows(rep["pipelines"]),
                                             right=list(range(1, len(pc.HEADERS))))))
    o = rep["overlap"]
    facts = [("Parallel overlap", f"{len(o['pairs'])} pair(s) touching the same files, {o['conflicts']} conflict(s), "
                                  f"{o['resolver_runs']} resolver run(s), {usd(o['resolver_cost'])}"),
             ("Verify reused", f"{rep.get('verify_saved_min', 0)} min saved"),
             ("Resolver runs saved", rep.get("resolver_runs_saved", 0))]
    if rep.get("resolver"):
        facts.append(("Resolver, 7 days", f"{usd(rep['resolver']['weekly_cost'])}, "
                                          f"{rep['resolver']['redone_resolutions']} redone"))
    mo = rep.get("models")
    if mo and mo["per_model"]:
        share = _na(None if mo["opus_share"] is None else round(mo["opus_share"] * 100), "{}%")
        facts.append(("Opus share", f"{share} of the cost ({usd(mo['opus_cost'])} of {usd(mo['cost'])})"))
    parts.append(kv(facts))
    if mo and mo["per_model"]:
        parts.append(section("By model", table(["MODEL", "RUNS", "COST", "ESCALATED", "ESCALATED COST"],
                                               [(k, m["runs"], usd(m["cost"]), m["escalated_runs"], usd(m["escalated_cost"]))
                                                for k, m in sorted(mo["per_model"].items())])))
    return "\n\n".join(p for p in parts if p)


def phone(d: dict) -> str:
    """Short plain-ASCII cost report for Telegram: total, one line per role, top 5 tickets, merges."""
    lines = [f"Cost since {when(d['since'])}: {usd(d['total'])} (API-equivalent on a subscription)"]
    lines += [f"{r['role']}: {usd(r['cost'])} ({r['runs']} runs)" for r in d["roles"]]
    if d["tickets"]:
        lines += ["", "Top tickets:"] + [f"{r['ticket_id']}: {usd(r['cost'])} ({r['runs']} runs)" for r in d["tickets"][:5]]
    m = d["merges"]
    if any(v["count"] for v in m.values()):
        lines += ["", "Merges: " + ", ".join(f"{k} {v['count']} ({usd(v['cost'])})" for k, v in m.items() if v["count"])]
    return "\n".join(lines)
