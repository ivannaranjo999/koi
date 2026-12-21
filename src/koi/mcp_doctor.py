"""`koi doctor` MCP checks: one `mcp <name>` check per used server, backed by a real probe. Never prints secrets."""
from __future__ import annotations

from koi import mcp_health, mcp_probe
from koi.mcp_health_cli import HINTS


def _mcp_servers(cfg) -> list:
    """Enabled servers assigned to at least one stage (deduplicated, in first-use order); [] if none or invalid."""
    from koi import mcp as mcp_mod
    try:
        servers = cfg.mcp.parsed()
        stages = cfg.workflow.stages
        stages = list(stages.values()) if isinstance(stages, dict) else list(stages)
        seen: dict[str, object] = {}
        for st in stages:
            for s, _u in mcp_mod.servers_for_stage(servers, st):
                seen.setdefault(s.name, s)
        return list(seen.values())
    except Exception:  # noqa: BLE001 - a bad definition is reported by config loading, not here
        return []


def _docker_ok(cfg) -> bool:
    from koi import doctor
    info = doctor._run(["docker", "info"])
    if info is None or info.returncode != 0:
        return False
    img = doctor._run(["docker", "image", "inspect", cfg.runner.image])
    return img is not None and img.returncode == 0


def _record(cfg, result) -> None:
    try:
        from koi.store import Store
        mcp_health.record(Store(cfg.db_path), result)
    except Exception:  # noqa: BLE001 - doctor works without a store
        pass


def check_mcp(cfg) -> list:
    """Probe each used MCP server; failed checks are warnings (`required=False`) with a concrete fix."""
    from koi.doctor import Check
    used = _mcp_servers(cfg)
    if not used:
        return []
    out: list = []
    docker_ok = cfg.runner.kind != "docker" or _docker_ok(cfg)
    for s in used:
        name = f"mcp {s.name}"
        if not docker_ok:
            if s.transport != "stdio":
                out.append(Check(name, True, f"{s.transport} server: Docker or the agent image is missing, probe skipped",
                                 required=False))
            continue  # `docker` / `agent image` checks already say what to fix
        try:
            r = mcp_health.probe_server(cfg, s.name)
        except Exception as e:  # noqa: BLE001
            out.append(Check(name, False, f"probe failed: {type(e).__name__}", "run `koi mcp test`", required=False))
            continue
        _record(cfg, r)
        warn = mcp_probe.localhost_warning(s, cfg.runner.kind)
        if r.status == "down":
            fix = HINTS.get(r.error_kind or "", "run `koi mcp test " + s.name + "`")
            out.append(Check(name, False, f"{r.error_kind}: {r.error}", fix, required=False))
        else:
            d = f"{r.status}, {r.latency_ms} ms, {len(r.tools)} tools"
            if s.transport != "stdio":
                d += "; the agent container needs outbound network to reach it"
            out.append(Check(name, True, d, required=False))
        if warn:
            out.append(Check(f"{name} network", False, warn, "use an address reachable from the container", required=False))
    return out
