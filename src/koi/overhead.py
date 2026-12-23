"""Multi-agent overhead report (no AI): what each stage costs, split vs unsplit tickets, parallel overlap.

Pure functions over the run store and the board; `koi cost --overhead` and `koi models` print it."""

from __future__ import annotations

import datetime as dt
import fnmatch
import json
from pathlib import Path

from koi import pipeline_compare, question_stats

EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}


def _parse(ts: str | None) -> dt.datetime | None:
    try:
        d = dt.datetime.fromisoformat(ts) if ts else None
    except ValueError:
        return None
    if d is not None and d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    return d


def turns_before_first_edit(workdir: str | None) -> int | None:
    """Assistant turns up to and including the first file-editing tool call in out/stream.jsonl.
    None (n/a) when the stream is missing or the agent never edited."""
    if not workdir:
        return None
    path = Path(workdir) / "out" / "stream.jsonl"
    try:
        lines = path.read_text(errors="replace").splitlines()
    except OSError:
        return None
    turns = 0
    for raw in lines:
        try:
            ev = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if not isinstance(ev, dict) or ev.get("type") != "assistant":
            continue
        turns += 1
        for b in (ev.get("message") or {}).get("content") or []:
            if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") in EDIT_TOOLS:
                return turns
    return None


def _runs(store, since_iso: str | None):
    q, args = "SELECT * FROM runs WHERE status != 'running'", []
    if since_iso:
        q += " AND started_at >= ?"
        args.append(since_iso)
    return store.db.execute(q + " ORDER BY id", args).fetchall()


def stages(rows) -> list[dict]:
    """Per ticket and role: runs, tokens, cache-read share of input, turns, cost."""
    acc: dict[tuple[str, str], dict] = {}
    for r in rows:
        a = acc.setdefault((r["ticket_id"], r["role"]), {
            "ticket": r["ticket_id"], "role": r["role"], "runs": 0, "input": 0, "cache_read": 0,
            "output": 0, "turns": 0, "cost": 0.0, "_edit": []})
        a["runs"] += 1
        a["input"] += r["input_tokens"] or 0
        a["cache_read"] += r["cache_read_tokens"] or 0
        a["output"] += r["output_tokens"] or 0
        a["turns"] += r["num_turns"] or 0
        a["cost"] += float(r["cost_usd"] or 0)
        e = turns_before_first_edit(r["workdir"])
        if e is not None:
            a["_edit"].append(e)
    out = []
    for a in acc.values():
        edits = a.pop("_edit")
        denom = a["input"] + a["cache_read"]
        a["tokens"] = denom + a["output"]
        a["cache_share"] = round(a["cache_read"] / denom, 3) if denom else None
        a["turns_before_edit"] = round(sum(edits) / len(edits), 1) if edits else None
        out.append(a)
    return sorted(out, key=lambda a: (a["ticket"], a["role"]))


def _group(tickets: list[str], rows, bounces: dict[str, int]) -> dict:
    ts = set(tickets)
    mine = [r for r in rows if r["ticket_id"] in ts]
    judged = [r["quality"] for r in mine if r["quality"] is not None]
    n = len(ts)
    cost = sum(float(r["cost_usd"] or 0) for r in mine)
    b = sum(bounces.get(t, 0) for t in ts)
    return {"units": 0, "tickets": n, "cost": cost, "bounces": b,
            "quality": round(sum(judged) / len(judged), 2) if judged else None}


def split_vs_unsplit(rows, board) -> dict:
    """Split parents (cost of the parent and its children together) against unsplit tickets."""
    tickets = board.tickets() if board is not None else []
    bounces = {t.id: int(t.meta.get("bounces") or 0) for t in tickets}
    parents = {str(t.meta.get("parent")) for t in tickets if t.meta.get("parent")}
    ran = {r["ticket_id"] for r in rows}
    split_units = []
    for p in sorted(parents):
        members = [p] + [t.id for t in tickets if str(t.meta.get("parent") or "") == p]
        if ran & set(members):
            split_units.append(members)
    in_split = {m for u in split_units for m in u}
    unsplit = [[t] for t in sorted(ran - in_split)]
    res = {}
    for name, units in (("split", split_units), ("unsplit", unsplit)):
        gs = [_group(u, rows, bounces) for u in units]
        n = len(gs)
        judged = [g["quality"] for g in gs if g["quality"] is not None]
        res[name] = {"units": n, "tickets": sum(g["tickets"] for g in gs),
                     "cost": sum(g["cost"] for g in gs),
                     "avg_cost": (sum(g["cost"] for g in gs) / n) if n else None,
                     "avg_bounces": (sum(g["bounces"] for g in gs) / n) if n else None,
                     "quality": round(sum(judged) / len(judged), 2) if judged else None}
    return res


def _share(a: list[str], b: list[str]) -> list[str]:
    out = []
    for x in a:
        for y in b:
            if x == y or fnmatch.fnmatch(x, y) or fnmatch.fnmatch(y, x):
                out.append(x if x == y else f"{x}~{y}")
    return sorted(set(out))


def _effective(repo, t) -> list[str]:
    """koi's own overlap rule: `touches` without union-merge files (CHANGELOG.md never conflicts)."""
    if repo is None:
        return [p for p in t.touches if (p.strip().lstrip("./") or p) != "CHANGELOG.md"]
    from koi import ops  # lazy: keep this module free of import cycles
    return ops.effective_touches(repo, t)


def overlaps(rows, board, store=None, now: dt.datetime | None = None, since_iso: str | None = None,
             repo=None) -> dict:
    """Ticket pairs whose runs were active at the same time and share `touches` (union-merge files
    such as CHANGELOG.md excluded, as the scheduler does), plus the resolver runs and conflict events
    of the tickets involved."""
    now = now or dt.datetime.now(dt.timezone.utc)
    spans: dict[str, tuple[dt.datetime, dt.datetime]] = {}
    for r in rows:
        s = _parse(r["started_at"])
        if s is None:
            continue
        e = _parse(r["ended_at"]) or now
        old = spans.get(r["ticket_id"])
        spans[r["ticket_id"]] = (min(old[0], s), max(old[1], e)) if old else (s, e)
    touches = {t.id: _effective(repo, t) for t in board.tickets()} if board is not None else {}
    ids = sorted(spans)
    pairs = []
    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            if spans[a][0] < spans[b][1] and spans[b][0] < spans[a][1]:
                shared = _share(touches.get(a, []), touches.get(b, []))
                if shared:
                    pairs.append({"tickets": [a, b], "shared": shared})
    involved = {t for p in pairs for t in p["tickets"]}
    res_runs = [r for r in rows if r["role"] == "resolver" and r["ticket_id"] in involved]
    conflicts = 0
    if store is not None and involved:
        conflicts = sum(1 for x in store.resolutions(since_iso) if x["ticket"] in involved and x["kind"] != "none")
    return {"pairs": pairs, "resolver_runs": len(res_runs),
            "resolver_cost": sum(float(r["cost_usd"] or 0) for r in res_runs), "conflicts": conflicts}


def models(rows) -> dict:
    """Runs and cost per model, the opus share of cost and what escalated runs (T-290) cost. No AI."""
    per: dict[str, dict] = {}
    for r in rows:
        m = per.setdefault(r["model"] or "?", {"runs": 0, "cost": 0.0, "escalated_runs": 0, "escalated_cost": 0.0})
        c = float(r["cost_usd"] or 0)
        m["runs"] += 1
        m["cost"] += c
        if r["escalated"]:
            m["escalated_runs"] += 1
            m["escalated_cost"] += c
    total = sum(m["cost"] for m in per.values())
    opus = sum(m["cost"] for k, m in per.items() if "opus" in k)
    esc_cost = sum(m["escalated_cost"] for m in per.values())
    return {"per_model": per, "cost": total, "opus_cost": opus,
            "opus_share": round(opus / total, 3) if total else None,
            "escalated_runs": sum(m["escalated_runs"] for m in per.values()), "escalated_cost": esc_cost,
            "escalated_opus_cost": sum(m["escalated_cost"] for k, m in per.items() if "opus" in k)}


def verify_saved_min(store, since_iso: str | None = None) -> float:
    """Minutes of merge verify that reuse of a koi check saved (sum of `saved_s` of merge decisions in the window)."""
    total = 0.0
    try:
        rows = store.decisions(None, 100000)
    except Exception:  # noqa: BLE001
        return 0.0
    since = _parse(since_iso)
    for d in rows:
        data = d.get("data")
        if d.get("kind") != "merge" or not isinstance(data, dict):
            continue
        s = data.get("saved_s")
        if not isinstance(s, (int, float)) or isinstance(s, bool):
            continue
        if since is not None and ((_parse(d.get("ts")) or since) < since):
            continue
        total += float(s)
    return round(total / 60, 1)


def resolver_runs_saved(store, since_iso: str | None = None) -> int:
    """Merges whose conflict needed no resolver run: replayed from git rerere memory or a kept resolved merge."""
    try:
        rows = store.decisions(None, 100000)
    except Exception:  # noqa: BLE001
        return 0
    since = _parse(since_iso)
    n = 0
    for d in rows:
        data = d.get("data")
        if d.get("kind") != "merge" or not isinstance(data, dict):
            continue
        if data.get("conflict") != "replayed" and not data.get("kept_resolution"):
            continue
        if since is not None and ((_parse(d.get("ts")) or since) < since):
            continue
        n += 1
    return n


def ticket_resolver(store, tid: str, max_runs: int = 0) -> dict | None:
    """Resolver effort of one ticket (None without runs): counter `resolver_runs:<id>`, else resolver `runs` rows."""
    import json
    try:
        data = json.loads(store.get(f"resolver_runs:{tid}") or "null")
    except (TypeError, ValueError):
        data = None
    if isinstance(data, dict):
        n, cost = int(data.get("runs") or 0), float(data.get("cost") or 0.0)
    else:  # no counter key: count the runs rows
        rows = store.db.execute("SELECT COUNT(*), COALESCE(SUM(cost_usd), 0) FROM runs WHERE ticket_id = ? AND role = 'resolver'",
                                (tid,)).fetchone()
        n, cost = int(rows[0]), float(rows[1])
    if n <= 0:
        return None
    of = str(max_runs) if max_runs > 0 else "unlimited"
    return {"runs": n, "max": max_runs, "cost": round(cost, 4),
            "text": f"resolver runs {n} of {of} (${cost:.2f})"}


def resolver_block(store, since_iso: str | None = None, now: dt.datetime | None = None) -> dict:
    """Resolver spend of the last 7 days and redone resolutions (per ticket: resolver conflict events minus 1)."""
    since = (now or dt.datetime.now(dt.timezone.utc)) - dt.timedelta(days=7)
    cost = 0.0
    for r in store.db.execute("SELECT started_at, cost_usd FROM runs WHERE role = 'resolver'").fetchall():
        t = _parse(r["started_at"])
        if t is not None and t >= since:
            cost += float(r["cost_usd"] or 0)
    per: dict[str, int] = {}
    for e in store.db.execute("SELECT ticket_id FROM events WHERE kind = 'conflict' AND message LIKE 'resolution=resolver%'"):
        if e["ticket_id"]:
            per[e["ticket_id"]] = per.get(e["ticket_id"], 0) + 1
    return {"weekly_cost": round(cost, 4), "redone_resolutions": sum(max(n - 1, 0) for n in per.values())}


def report(store, board=None, since_iso: str | None = None, now: dt.datetime | None = None, repo=None,
           work_branch: str | None = None) -> dict:
    rows = _runs(store, since_iso)
    return {"verify_saved_min": verify_saved_min(store, since_iso),
            "resolver_runs_saved": resolver_runs_saved(store, since_iso), "resolver": resolver_block(store, since_iso),
            "stages": stages(rows),
            "split": split_vs_unsplit(rows, board),
            "overlap": overlaps(rows, board, store, now, since_iso, repo), "models": models(rows),
            "questions": question_stats.report(store, since_iso),
            "pipelines": pipeline_compare.report(store, board, repo, since_iso, work_branch)}


def _na(v, fmt="{}"):
    return "n/a" if v is None else fmt.format(v)


def report_text(rep: dict) -> str:
    saved = f"Merge verify minutes saved by reusing koi check results: {rep.get('verify_saved_min', 0)}"
    saved += f"\nResolver runs saved: {rep.get('resolver_runs_saved', 0)}"
    if rep.get("resolver"):
        saved += (f"\nResolver spend (7 days): ${rep['resolver']['weekly_cost']:.2f}; "
                  f"redone resolutions: {rep['resolver']['redone_resolutions']}")
    if rep.get("questions"):
        saved += "\n" + question_stats.line(rep["questions"])
    if not rep["stages"]:
        return "Multi-agent overhead: no finished runs yet\n" + saved
    out = ["Multi-agent overhead (no AI; cache = cache-read share of input tokens, edit = turns before first edit)"]
    for s in rep["stages"]:
        out.append(f"  {s['ticket']:<8} {s['role']:<10} runs={s['runs']:<2} tokens={s['tokens']:<9} "
                   f"cache={_na(None if s['cache_share'] is None else round(s['cache_share'] * 100), '{}%'):<5} turns={s['turns']:<4} "
                   f"edit={_na(s['turns_before_edit'])}  ${s['cost']:.2f}")
    out.append("Split vs unsplit tickets (a split counts the parent and its children as one unit)")
    for k in ("split", "unsplit"):
        g = rep["split"][k]
        out.append(f"  {k:<8} units={g['units']} tickets={g['tickets']} avg cost={_na(g['avg_cost'], '${:.2f}')} "
                   f"avg bounces={_na(g['avg_bounces'], '{:.1f}')} quality={_na(g['quality'])}")
    o = rep["overlap"]
    out.append(f"Parallel overlap with shared touches: {len(o['pairs'])} pair(s), resolver runs={o['resolver_runs']} "
               f"(${o['resolver_cost']:.2f}), conflicts={o['conflicts']}")
    for p in o["pairs"]:
        out.append(f"  {' + '.join(p['tickets'])}: {', '.join(p['shared'])}")
    out.append(saved)
    if rep.get("pipelines"):
        out.append(pipeline_compare.report_text(rep["pipelines"]))
    mo = rep.get("models")
    if mo and mo["per_model"]:
        share = _na(None if mo["opus_share"] is None else round(mo["opus_share"] * 100), "{}%")
        out.append(f"Models: opus share of cost {share} (${mo['opus_cost']:.2f} of ${mo['cost']:.2f}); escalated runs "
                   f"{mo['escalated_runs']} (${mo['escalated_cost']:.2f}, of which opus ${mo['escalated_opus_cost']:.2f})")
        for k, m in sorted(mo["per_model"].items()):
            out.append(f"  {k:<28} runs={m['runs']:<3} ${m['cost']:.2f}  escalated={m['escalated_runs']} (${m['escalated_cost']:.2f})")
    return "\n".join(out)


def summary(rep: dict) -> dict | None:
    """Headline numbers of a report (None without finished runs): totals, split vs unsplit cost, re-read share."""
    st = rep["stages"]
    if not st:
        return None
    inp = sum(s["input"] for s in st)
    cached = sum(s["cache_read"] for s in st)
    return {"tickets": len({s["ticket"] for s in st}), "runs": sum(s["runs"] for s in st),
            "tokens": sum(s["tokens"] for s in st), "cost": sum(s["cost"] for s in st),
            "split_cost": rep["split"]["split"]["cost"], "unsplit_cost": rep["split"]["unsplit"]["cost"],
            "reread_share": round(cached / (inp + cached), 3) if inp + cached else None,
            "opus_share": (rep.get("models") or {}).get("opus_share"),
            "escalated_cost": (rep.get("models") or {}).get("escalated_cost", 0.0)}


def weekly_line(rep: dict) -> str | None:
    """One Log line for the week (no AI), None when there is nothing to say."""
    s = summary(rep)
    if s is None:
        return None
    share = "n/a" if s["reread_share"] is None else f"{round(s['reread_share'] * 100)}%"
    return (f"Weekly overhead: {s['tickets']} tickets, {s['runs']} runs, {s['tokens']} tokens, ${s['cost']:.2f}; "
            f"split ${s['split_cost']:.2f} vs unsplit ${s['unsplit_cost']:.2f}; re-read (cache) share {share}; "
            f"opus share {_na(None if s['opus_share'] is None else round(s['opus_share'] * 100), '{}%')}, "
            f"escalated runs ${s['escalated_cost']:.2f}")
