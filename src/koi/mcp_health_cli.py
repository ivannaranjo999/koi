"""`koi mcp test` / `koi mcp status` and the check after `koi mcp add/edit`. Never prints secret values."""
from __future__ import annotations

import sys
from datetime import datetime, timezone

from koi import mcp_health, mcp_probe
from koi.store import Store

HINTS = {
    "missing_binary": "install it in the agent image / set `runner.image`, see docs/settings.md",
    "missing_env": "set the variable in ~/.koi/config/secrets.env or the project .env",
    "unreachable": "the URL is not reachable from the container/host",
    "auth": "check the token",
    "timeout": "server slow or hanging",
}
def _line(r) -> str:
    """`docs  down  missing_env: ... (fix: ...)` or `docs  ok  120ms  4 tools`."""
    if r.status == "down":
        hint = HINTS.get(r.error_kind or "", "")
        return f"{r.server}  down  {r.error_kind}: {r.error}" + (f" (fix: {hint})" if hint else "")
    return f"{r.server}  {r.status}  {r.latency_ms}ms  {len(r.tools)} tools"


def _probe_all(cfg, names: list[str]) -> int:
    store, bad = Store(cfg.db_path), 0
    for n in names:
        try:
            r = mcp_health.probe_server(cfg, n)
        except ValueError as e:
            print(f"koi: {e}", file=sys.stderr)
            bad += 1
            continue
        mcp_health.record(store, r)
        print(_line(r))
        bad += r.status == "down"
        w = mcp_probe.localhost_warning(cfg.mcp.parsed()[n], cfg.runner.kind)
        if w:
            print(f"warning: {w}")
    return bad


def cmd_test(args) -> int:
    from koi import cli

    cfg = cli._cfg(args)
    servers = cfg.mcp.parsed()
    if len(args.names) > 1:
        raise SystemExit("koi: koi mcp test takes at most one NAME")
    names = args.names or [n for n, s in servers.items() if s.enabled]
    if not names:
        print("no enabled MCP servers")
        return 0
    return 1 if _probe_all(cfg, names) else 0


def _ago(ts: str) -> str:
    try:
        t = datetime.fromisoformat(ts)
        s = int((datetime.now(timezone.utc) - t).total_seconds())
    except (ValueError, TypeError):
        return "?"
    return f"{s}s ago" if s < 120 else f"{s // 60} min ago" if s < 7200 else f"{s // 3600} h ago"


def cmd_status(args) -> int:
    from koi import cli

    cfg = cli._cfg(args)
    servers = cfg.mcp.parsed()
    from koi import textfmt

    if not servers:
        return textfmt.empty("No MCP servers.")
    data = mcp_health.load(Store(cfg.db_path))
    rows = []
    for n in sorted(servers):
        e = data.get(n)
        if not e:
            rows.append((n, "unchecked", "-", "-", "-", "-"))
            continue
        err = f"{e.get('error_kind')}: {e.get('error')}" if e.get("status") == "down" else "-"
        rows.append((n, e.get("status", "?"), f"{e.get('latency_ms', 0)}ms", len(e.get("tools") or []),
                     _ago(e.get("checked_at", "")), textfmt.plain(err)))
    print(textfmt.table(["NAME", "STATE", "LATENCY", "TOOLS", "CHECKED", "ERROR"], rows, flex=5, right=[2, 3]))
    return 0


def after_change(args, name: str, pname: str | None) -> None:
    """One probe after add/edit; a failure only warns. Needs a project (for the store and the runner)."""
    if getattr(args, "no_test", False):
        return
    from koi import cli, config as config_mod
    from koi.kai import inside

    if inside.inside():
        print(f"(health check skipped; {inside.on_host(f'koi mcp test {name}' + (f' -p {pname}' if pname else ''))})")
        return
    try:
        cfg = config_mod.load(pname) if pname else cli._cfg(args)
        if name not in cfg.mcp.parsed():
            return
        if _probe_all(cfg, [name]):
            print(f"warning: {name} is saved but its health check failed (see above)", file=sys.stderr)
    except (SystemExit, Exception) as e:  # noqa: BLE001 - never fail the edit because of the check
        print(f"(health check skipped: {e})" if str(e) else "(health check skipped)")
