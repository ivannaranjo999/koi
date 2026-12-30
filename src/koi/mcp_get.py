"""`koi get mcp` and `koi describe mcp`: the servers, their last health result and their use. Never prints secret values.

Of plain environment values and headers only the names are shown, and what looks like a secret in a command, an
address or an error is hidden: people put tokens there by mistake.
"""
from __future__ import annotations

import os
import sys

from koi import cli_scope, config as config_mod, mcp as mcp_mod, mcp_cli, mcp_health, mcp_usage_cli, run_redact, textfmt
from koi.kai import inside
from koi.mcp_health_cli import ago, problem
from koi.store import Store
from koi.things import output


def _project(args) -> tuple[str | None, config_mod.Config | None]:
    """(name, its config) of -p, KOI_PROJECT or the repo; (None, None) = only the machine-wide servers. The config is
    None when it does not load: a server with a mistake must still be shown."""
    name = getattr(args, "project", None) or os.environ.get("KOI_PROJECT")
    if name and not config_mod.exists(name):
        raise cli_scope.fail(f"no project named {name!r} (run `koi init`)")
    try:
        cfg = config_mod.load(name) if name else config_mod.find_project(None)
        return cfg.name, cfg
    except SystemExit:  # several projects, none of them here
        print("Only machine-wide servers: pass -p NAME for a project's servers, health and usage.", file=sys.stderr)
    except Exception as e:  # noqa: BLE001 - see above
        print(f"koi: health and usage are left out, the settings do not load: {e}", file=sys.stderr)
    return name, None


def _stages(pname: str | None) -> dict[str, list[str]]:
    """server -> the stages that use it."""
    out: dict[str, list[str]] = {}
    if pname:
        try:
            wf, _ = mcp_cli._workflow(pname)
        except ValueError:
            return out
        for st in wf.stages:
            for use in mcp_mod.parse_uses(st.id, st.mcp) if st.mcp else []:
                out.setdefault(use.server, []).append(st.id)
    return out


def _rows(pname: str | None, cfg) -> list[dict]:
    levels = {"machine-wide": mcp_cli._own("global_default", None)}
    if pname:
        levels["project"] = mcp_cli._own("project", pname)
    clean = run_redact.cleaner(cfg) if cfg else run_redact.hide_assigned
    stages, health = _stages(pname), mcp_health.load(Store(cfg.db_path)) if cfg else {}
    out = []
    for name, raw in sorted(mcp_cli._effective(pname).items()):
        row = {"name": name, "scope": [k for k, v in levels.items() if name in v]}
        try:
            s = mcp_mod.validate_server(name, raw)
        except ValueError as e:
            out.append({**row, "state": "invalid", "error": clean(str(e))})
            continue
        found = health.get(name)
        out.append({
            **row, "state": "enabled" if s.enabled else "disabled", "error": None, "transport": s.transport,
            "writes_outside_repo": s.writes_outside_repo, "description": clean(s.description),
            "command": clean(" ".join([s.command, *s.args])) if s.transport == "stdio" else None,
            "url": clean(s.url) or None, "env": sorted(s.env), "headers": sorted(s.headers),
            "secrets": {v: inside.secret_state(mcp_cli._secret_is_set(pname, v), "missing")
                        for v in [*s.secret_env, *s.secret_headers.values()]},
            "stages": stages.get(name, []),
            "health": found and {k: clean(str(v)) if k == "error" else v for k in
                                 ("status", "latency_ms", "tools", "checked_at", "error_kind", "error")
                                 for v in [found.get(k)]}})
    return out


def _load(args) -> tuple[list[dict], config_mod.Config | None]:
    pname, cfg = _project(args)
    rows = _rows(pname, cfg)
    return [r for r in rows if not args.name or r["name"] == args.name], cfg


def _unknown(name: str) -> int:
    print(f"koi: no server {name!r} (see `koi get mcp`)", file=sys.stderr)
    return 1


def _state(r: dict) -> str:
    return r["state"] + (", writes outside repo" if r.get("writes_outside_repo") else "")


def _health(r: dict, fix: bool = False) -> str:
    h = r.get("health")
    if not h:
        return "unchecked"
    if h["status"] == "down":
        return "down, " + textfmt.plain(problem(h["error_kind"], h["error"], fix))
    return f"{h['status']}, {h['latency_ms'] or 0}ms, {len(h['tools'] or [])} tools"


def _secrets(r: dict) -> str:
    return ", ".join(f"{var}: {state}" for var, state in r.get("secrets", {}).items()) or "-"


def _what(r: dict) -> str:
    return textfmt.plain(r["error"] or r["command"] or r["url"])


def get_mcp(args) -> int:
    rows, _ = _load(args)
    if args.name and not rows:
        return _unknown(args.name)
    if args.output:
        output.show(args.output, rows[0] if args.name else rows, ident=lambda r: r["name"])
        return 0
    if not rows:
        return textfmt.empty("No MCP servers defined (add one with koi create mcp NAME ...).")
    print(textfmt.table(
        ["NAME", "SCOPE", "STATE", "HEALTH", "CHECKED", "STAGES", "SECRETS", "COMMAND"],
        [(r["name"], ", ".join(r["scope"]) or "-", _state(r), _health(r), ago(r["health"]["checked_at"]) if r.get("health") else "-",
          ", ".join(r.get("stages", [])) or "-", _secrets(r), _what(r)) for r in rows], flex=7, shrink=[3]))
    return 0


def _describe(r: dict) -> str:
    h = r.get("health") or {}
    return textfmt.kv([
        ("Name", r["name"]), ("Defined", ", ".join(r["scope"])), ("State", _state(r)), ("Error", r["error"]),
        ("Description", r.get("description") or None), ("Transport", r.get("transport")), ("Command", r.get("command")),
        ("Address", r.get("url")), ("Environment", ", ".join(r.get("env", [])) or None),
        ("Headers", ", ".join(r.get("headers", [])) or None), ("Secrets", _secrets(r)),
        ("Stages", ", ".join(r.get("stages", [])) or "-"), ("Health", _health(r, fix=True)),
        ("Checked", ago(h["checked_at"]) if h else None), ("Tools", ", ".join(map(str, h.get("tools") or [])) or None)])


def describe_mcp(args) -> int:
    """Definition, stages and health of one server or all, then what the agents used in the period."""
    rows, cfg = _load(args)
    usage = mcp_usage_cli.report(cfg, args.period, args.name) if cfg else {}
    if args.name and not rows and not usage.get("servers"):  # a removed server may still have been used
        return _unknown(args.name)
    if args.output:
        output.show(args.output, {**usage, "definitions": rows})
        return 0
    blocks = [_describe(r) for r in rows]
    if usage and usage["servers"]:
        blocks.append(mcp_usage_cli.render(usage))
    print("\n\n".join(blocks), end="\n" if blocks else "")
    if usage and not usage["servers"]:
        return textfmt.empty(mcp_usage_cli.nothing(usage))
    return 0
