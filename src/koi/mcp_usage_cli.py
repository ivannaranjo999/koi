"""`koi mcp usage [NAME] [--period ...] [--json]` (T-373)."""

from __future__ import annotations

import json
import sys

from koi import mcp_report, ops
from koi.store import Store


def cmd_usage(args) -> int:
    from koi import cli

    names = getattr(args, "names", None) or []
    if len(names) > 1:
        print("koi mcp usage takes at most one server NAME", file=sys.stderr)
        return 2
    name = names[0] if names else None
    period = getattr(args, "period", None) or "week"
    since = ops.period_start(period).isoformat()
    cfg = cli._cfg(args)
    store = Store(cfg.db_path)
    rep = mcp_report.report(store, since, server=name)
    try:
        enabled = mcp_report.enabled_by_stage(cfg.mcp.parsed(), cfg.workflow.stages)
    except Exception:  # noqa: BLE001 - a bad config is reported by config loading; fall back to the newest run
        enabled = None
    hints = [h for h in mcp_report.unused(store, enabled=enabled) if not name or h["server"] == name]
    if getattr(args, "json", False):
        print(json.dumps({"since": since, "period": period, **rep, "unused": hints}, indent=2))
        return 0
    if not rep["servers"]:
        print(f"No MCP usage recorded since {since[:16].replace('T', ' ')} ({period}).")
        return 0
    print(f"MCP usage ({period}, since {since[:16].replace('T', ' ')}; tokens are estimates)")
    print(f"  {'server':<16}{'runs':>5}{'used':>5}{'calls':>7}{'err%':>6}{'avg res':>9}{'schema/run':>11}{'est tokens':>11}{'est $':>8}")
    for s in rep["servers"]:
        print(f"  {s['server']:<16}{s['runs']:>5}{s['used_runs']:>5}{s['calls']:>7}{s['error_rate'] * 100:>5.0f}%"
              f"{s['avg_result_tokens']:>9}{s['schema_tokens_per_run']:>11}{s['est_tokens']:>11}{s['est_usd']:>8.2f}")
    if rep["tools"]:
        print("Tools:")
        for t in rep["tools"]:
            print(f"  {t['server'] + '.' + t['tool']:<32}{t['calls']:>6} calls{t['error_rate'] * 100:>5.0f}% err"
                  f"{t['avg_result_tokens']:>8} avg tokens  last {(t['last_used'] or '-')[:16]}")
    if hints:
        print("Hints:")
        for h in hints:
            print(f"  {h['text']}")
    return 0
