"""MCP usage report over the rows `store_mcp` keeps (T-373). Pure functions, no printing."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

MIN_RUNS = 5


def _rate(a: int, b: int) -> float:
    return round(a / b, 3) if b else 0.0


def _shares(runs: list[dict], tokens: dict[tuple[int, str], int]) -> dict[tuple[int, str], float]:
    """USD share of each run's real cost per (run, server); never above the run cost."""
    by_run: dict[int, list[tuple[str, int]]] = defaultdict(list)
    info = {}
    for r in runs:
        info[r["run_id"]] = r
        by_run[r["run_id"]].append((r["server"], tokens.get((r["run_id"], r["server"]), 0)))
    out: dict[tuple[int, str], float] = {}
    for rid, items in by_run.items():
        r = info[rid]
        cost = r.get("cost_usd") or 0.0
        denom = (r.get("input_tokens") or 0) + (r.get("cache_read_tokens") or 0)
        if cost <= 0 or denom <= 0:
            continue
        part = {s: cost * t / denom for s, t in items}
        tot = sum(part.values())
        scale = cost / tot if tot > cost else 1.0
        for s, v in part.items():
            out[(rid, s)] = v * scale
    return out


def report(store, since_iso: str, *, server: str | None = None, stage: str | None = None,
           ticket: str | None = None) -> dict[str, Any]:
    runs = [r for r in store.mcp_runs_since(since_iso)
            if (not stage or r["stage"] == stage) and (not ticket or r["ticket_id"] == ticket)]
    ids = {r["run_id"] for r in runs}
    calls = [c for c in store.mcp_calls_since(since_iso) if c["run_id"] in ids]
    res: dict[tuple[int, str], int] = defaultdict(int)
    for c in calls:
        res[(c["run_id"], c["server"])] += c["result_tokens"] or 0
    tokens = {(r["run_id"], r["server"]): res[(r["run_id"], r["server"])] + (r["schema_tokens"] or 0) * (r["turns"] or 0)
              for r in runs}
    usd = _shares(runs, tokens)

    srv: dict[str, dict] = {}
    for r in runs:
        s = srv.setdefault(r["server"], {"server": r["server"], "runs": 0, "used_runs": 0, "calls": 0, "errors": 0,
                                         "result_tokens": 0, "fixed_tokens": 0, "est_usd": 0.0, "last_used": None,
                                         "_schema": 0})
        k = (r["run_id"], r["server"])
        s["runs"] += 1
        s["_schema"] += r["schema_tokens"] or 0
        s["fixed_tokens"] += (r["schema_tokens"] or 0) * (r["turns"] or 0)
        s["est_usd"] += usd.get(k, 0.0)
    tool: dict[tuple[str, str], dict] = {}
    used: set[tuple[int, str]] = set()
    for c in calls:
        s = srv[c["server"]]
        n = c["calls"] or 0
        s["calls"] += n
        s["errors"] += c["errors"] or 0
        s["result_tokens"] += c["result_tokens"] or 0
        t = tool.setdefault((c["server"], c["tool"]), {"server": c["server"], "tool": c["tool"], "calls": 0, "errors": 0,
                                                       "result_tokens": 0, "last_used": None})
        t["calls"] += n
        t["errors"] += c["errors"] or 0
        t["result_tokens"] += c["result_tokens"] or 0
        if n > 0:
            used.add((c["run_id"], c["server"]))
            for x in (s, t):
                if not x["last_used"] or c["ts"] > x["last_used"]:
                    x["last_used"] = c["ts"]
    for _rid, name in used:
        srv[name]["used_runs"] += 1
    for s in srv.values():
        s["schema_tokens_per_run"] = round(s.pop("_schema") / s["runs"]) if s["runs"] else 0
        s["est_tokens"] = s["result_tokens"] + s["fixed_tokens"]
        s["error_rate"] = _rate(s["errors"], s["calls"])
        s["avg_result_tokens"] = round(s["result_tokens"] / s["calls"]) if s["calls"] else 0
        s["est_usd"] = round(s["est_usd"], 4)
    for t in tool.values():
        t["error_rate"] = _rate(t["errors"], t["calls"])
        t["avg_result_tokens"] = round(t["result_tokens"] / t["calls"]) if t["calls"] else 0
    if server:
        srv = {k: v for k, v in srv.items() if k == server}
    tools = sorted((t for t in tool.values() if not server or t["server"] == server),
                   key=lambda t: (-t["calls"], t["server"], t["tool"]))
    servers = sorted(srv.values(), key=lambda s: (-s["est_tokens"], s["server"]))
    per_t: dict[str, dict] = {}
    for r in runs:
        if server and r["server"] != server:
            continue
        k = (r["run_id"], r["server"])
        t = per_t.setdefault(r["ticket_id"], {"ticket_id": r["ticket_id"], "est_tokens": 0, "est_usd": 0.0})
        t["est_tokens"] += tokens[k]
        t["est_usd"] = round(t["est_usd"] + usd.get(k, 0.0), 4)
    tickets = sorted(per_t.values(), key=lambda t: (-t["est_tokens"], t["ticket_id"] or ""))
    totals = {"calls": sum(s["calls"] for s in servers), "errors": sum(s["errors"] for s in servers),
              "est_tokens": sum(s["est_tokens"] for s in servers),
              "est_usd": round(sum(s["est_usd"] for s in servers), 4)}
    return {"servers": servers, "tools": tools, "tickets": tickets, "totals": totals}


def enabled_by_stage(servers: dict, stages) -> dict[str, set[str]]:
    """Stage id -> names of the enabled servers assigned to it in the config (stages: list or dict values)."""
    from koi import mcp as mcp_mod
    stages = list(stages.values()) if isinstance(stages, dict) else list(stages)
    return {st.id: {s.name for s, _u in mcp_mod.servers_for_stage(servers, st)} for st in stages}


def unused(store, last_n: int = 20, min_share: float = 0.1, *,
           enabled: dict[str, set[str]] | None = None) -> list[dict[str, Any]]:
    """Servers still enabled for a stage but called in under `min_share` of the runs where they were enabled,
    among the stage's last `last_n` MCP runs. "Still enabled" = assigned to the stage in `enabled` (from the
    current config, see `enabled_by_stage`; a stage missing there gets no hints); when `enabled` is None,
    present in the stage's newest MCP run. Either way a server removed from the stage gets no hint."""
    out = []
    for st in store.mcp_stages():
        hist = store.mcp_stage_history(st, limit=last_n)
        if not hist:
            continue
        if enabled is not None:
            current = enabled.get(st, set())
        else:
            newest = max(h["run_id"] for h in hist)
            current = {h["server"] for h in hist if h["run_id"] == newest}
        per: dict[str, list[dict]] = defaultdict(list)
        for h in hist:
            per[h["server"]].append(h)
        for name, rows in sorted(per.items()):
            n = len(rows)
            if name not in current or n < MIN_RUNS:
                continue
            used = sum(1 for h in rows if h["calls"] > 0)
            if used / n >= min_share:
                continue
            tpr = round(sum((h["schema_tokens"] or 0) * (h["turns"] or 0) for h in rows) / n)
            out.append({"stage": st, "server": name, "used": used, "runs": n, "tokens_per_run": tpr,
                        "text": f"{name} costs ~{tpr} tokens per run, used in {used} of the last {n} runs of stage "
                                f"{st}: disable it for this stage? (koi mcp assign {st} ...)"})
    return out


def run_detail(store, run_id: int) -> dict[str, Any]:
    d = store.mcp_for_run(run_id)
    for s in d["servers"]:
        s["fixed_tokens"] = (s["schema_tokens"] or 0) * (s["turns"] or 0)
    return d


def cost_lines(store, since_iso: str) -> list[str]:
    rep = report(store, since_iso)
    t = rep["totals"]
    if not rep["servers"]:
        return []
    lines = [f"MCP (estimated): {t['calls']} calls, {t['errors']} errors, ~{t['est_tokens']} tokens "
             f"(~${t['est_usd']:.2f} share of cost)"]
    for x in rep["tickets"][:5]:
        lines.append(f"  {x['ticket_id']:<10} ~{x['est_tokens']} tokens (~${x['est_usd']:.2f})")
    return lines
