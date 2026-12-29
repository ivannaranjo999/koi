"""The usage part of `koi describe mcp`: calls, errors and estimated tokens per server and tool."""

from __future__ import annotations

from koi import mcp_report, ops_cost, textfmt as tf
from koi.store import Store


def report(cfg, period: str, name: str | None = None) -> dict:
    """{since, period, servers, tools, totals, unused} of all servers or one."""
    since = ops_cost.period_start(period).isoformat()
    store = Store(cfg.db_path)
    rep = mcp_report.report(store, since, server=name)
    try:
        enabled = mcp_report.enabled_by_stage(cfg.mcp.parsed(), cfg.workflow.stages)
    except Exception:  # noqa: BLE001 - a bad config is reported by config loading; fall back to the newest run
        enabled = None
    hints = [h for h in mcp_report.unused(store, enabled=enabled) if not name or h["server"] == name]
    return {"since": since, "period": period, **rep, "unused": hints}


def nothing(rep: dict) -> str:
    return f"No MCP usage recorded since {tf.when(rep['since'])} ({rep['period']})."


def render(rep: dict) -> str:
    """The report as tables, for one with servers."""
    out = [tf.section(f"Usage, since {tf.when(rep['since'])} ({rep['period']}; tokens are estimates)", tf.table(
        ["SERVER", "RUNS", "USED IN", "CALLS", "ERRORS", "AVG RESULT", "SCHEMA/RUN", "TOKENS", "COST"],
        [(s["server"], s["runs"], s["used_runs"], s["calls"], f"{s['error_rate'] * 100:.0f}%",
          tf.human(s["avg_result_tokens"]), tf.human(s["schema_tokens_per_run"]), tf.human(s["est_tokens"]),
          tf.usd(s["est_usd"])) for s in rep["servers"]]))]
    if rep["tools"]:
        out.append(tf.section("Tools", tf.table(
            ["TOOL", "CALLS", "ERRORS", "AVG RESULT", "LAST USED"],
            [(f"{t['server']}.{t['tool']}", t["calls"], f"{t['error_rate'] * 100:.0f}%",
              tf.human(t["avg_result_tokens"]), tf.when(t["last_used"])) for t in rep["tools"]])))
    if rep["unused"]:
        out.append(tf.section("Hints", "\n".join(tf.plain(h["text"]) for h in rep["unused"])))
    return "\n\n".join(out)
