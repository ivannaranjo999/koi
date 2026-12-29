"""`koi mcp usage [NAME] [--period ...] [--json]`."""

from __future__ import annotations

import json
import sys

from koi import mcp_report, ops_cost
from koi.store import Store


def cmd_usage(args) -> int:
    from koi import cli

    names = getattr(args, "names", None) or []
    if len(names) > 1:
        print("koi mcp usage takes at most one server NAME", file=sys.stderr)
        return 2
    name = names[0] if names else None
    period = getattr(args, "period", None) or "week"
    since = ops_cost.period_start(period).isoformat()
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
    from koi import textfmt as tf

    if not rep["servers"]:
        return tf.empty(f"No MCP usage recorded since {tf.when(since)} ({period}).")
    print(tf.section(f"Servers, since {tf.when(since)} ({period}; tokens are estimates)", tf.table(
        ["SERVER", "RUNS", "USED IN", "CALLS", "ERRORS", "AVG RESULT", "SCHEMA/RUN", "TOKENS", "COST"],
        [(s["server"], s["runs"], s["used_runs"], s["calls"], f"{s['error_rate'] * 100:.0f}%",
          tf.human(s["avg_result_tokens"]), tf.human(s["schema_tokens_per_run"]), tf.human(s["est_tokens"]),
          tf.usd(s["est_usd"])) for s in rep["servers"]])))
    if rep["tools"]:
        print("\n" + tf.section("Tools", tf.table(
            ["TOOL", "CALLS", "ERRORS", "AVG RESULT", "LAST USED"],
            [(f"{t['server']}.{t['tool']}", t["calls"], f"{t['error_rate'] * 100:.0f}%",
              tf.human(t["avg_result_tokens"]), tf.when(t["last_used"])) for t in rep["tools"]])))
    if hints:
        print("\n" + tf.section("Hints", "\n".join(tf.plain(h["text"]) for h in hints)))
    return 0
