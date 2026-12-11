"""MCP registry: server definitions, stage assignment and `--mcp-config` generation. Pure: no engine, no I/O.

Servers live in the `mcp.servers` setting (machine-wide `defaults:` in config/koi.yaml, overridable per project;
see settings.py). A workflow stage lists the servers it may use in `mcp:` (workflow.py). `build_config` turns
the enabled, assigned (and, for `writes_outside_repo`, approved) servers into Claude Code's
`{"mcpServers": {...}}` document.

Secret VALUES never appear here: `secret_env` / `secret_headers` hold variable NAMES, the generated document
references them as `${NAME}` (Claude Code expands them from the agent's environment) and `secret_names`
tells the caller which variables to pass into the run. koi's own credentials (git push, Anthropic, Telegram)
cannot be named.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

TRANSPORTS = ("stdio", "http", "sse")
NAME_RE = re.compile(r"^[a-z0-9_-]+$")
VAR_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
TOOL_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
# koi's own credentials: never handed to an MCP server (T-190: no git push credentials)
FORBIDDEN_SECRETS = {"GITHUB_TOKEN", "GH_TOKEN", "GITHUB_PAT", "ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN",
                     "TELEGRAM_BOT_TOKEN"}
_KEYS = {"transport", "command", "args", "url", "env", "secret_env", "headers", "secret_headers", "description",
         "enabled", "writes_outside_repo", "approved_stages"}


@dataclass
class Server:
    name: str
    transport: str = "stdio"
    command: str = ""
    args: list[str] = field(default_factory=list)
    url: str = ""
    env: dict[str, str] = field(default_factory=dict)
    secret_env: list[str] = field(default_factory=list)
    headers: dict[str, str] = field(default_factory=dict)
    secret_headers: dict[str, str] = field(default_factory=dict)
    description: str = ""
    enabled: bool = True
    writes_outside_repo: bool = False
    approved_stages: list[str] = field(default_factory=list)


@dataclass
class Use:
    """One entry of a stage's `mcp:` list."""
    server: str
    allow: list[str] = field(default_factory=list)
    deny: list[str] = field(default_factory=list)


def _str_map(where: str, v: Any) -> dict[str, str]:
    if not isinstance(v, dict) or not all(isinstance(k, str) and isinstance(x, (str, int, float, bool))
                                          for k, x in v.items()):
        raise ValueError(f"{where} must be a mapping of text values")
    return {k: str(x) for k, x in v.items()}


def _str_list(where: str, v: Any) -> list[str]:
    if not isinstance(v, list) or not all(isinstance(x, str) and x.strip() for x in v):
        raise ValueError(f"{where} must be a list of text values")
    return list(v)


def _secret_name(where: str, n: str) -> None:
    if not VAR_RE.match(n):
        raise ValueError(f"{where}: {n!r} is not a variable name (letters, digits, underscore)")
    if n.upper() in FORBIDDEN_SECRETS:
        raise ValueError(f"{where}: {n} is one of koi's own credentials and cannot be given to an MCP server")


def validate_server(name: str, d: Any) -> Server:
    """One server definition -> `Server`. Raises ValueError with a message naming the server and the field."""
    if not isinstance(name, str) or not NAME_RE.match(name):
        raise ValueError(f"mcp server name {name!r}: use lowercase letters, digits, - and _")
    w = f"mcp server {name!r}"
    if not isinstance(d, dict):
        raise ValueError(f"{w} must be a mapping")
    unknown = set(d) - _KEYS
    if unknown:
        raise ValueError(f"{w}: unknown keys {', '.join(sorted(map(str, unknown)))}")
    transport = d.get("transport", "stdio")
    if transport not in TRANSPORTS:
        raise ValueError(f"{w}: transport must be one of {', '.join(TRANSPORTS)} (got {transport!r})")
    s = Server(name=name, transport=transport)
    for key in ("command", "url", "description"):
        v = d.get(key, "")
        if v is None:
            v = ""
        if not isinstance(v, str):
            raise ValueError(f"{w}: {key} must be text")
        setattr(s, key, v.strip())
    if transport == "stdio":
        if not s.command:
            raise ValueError(f"{w}: a stdio server needs a command")
        if s.url:
            raise ValueError(f"{w}: url is only used with transport http or sse")
    else:
        if not s.url:
            raise ValueError(f"{w}: a {transport} server needs a url")
        if not re.match(r"^https?://\S+$", s.url):
            raise ValueError(f"{w}: url must start with http:// or https://")
        if s.command or d.get("args"):
            raise ValueError(f"{w}: command and args are only used with transport stdio")
    s.args = _str_list(f"{w}: args", d.get("args") or [])
    s.env = _str_map(f"{w}: env", d.get("env") or {})
    s.headers = _str_map(f"{w}: headers", d.get("headers") or {})
    s.secret_env = _str_list(f"{w}: secret_env", d.get("secret_env") or [])
    for n in s.secret_env:
        _secret_name(f"{w}: secret_env", n)
    s.secret_headers = _str_map(f"{w}: secret_headers", d.get("secret_headers") or {})
    for n in s.secret_headers.values():
        _secret_name(f"{w}: secret_headers", n)
    if transport == "stdio" and (s.headers or s.secret_headers):
        raise ValueError(f"{w}: headers are only used with transport http or sse")
    for key in ("enabled", "writes_outside_repo"):
        v = d.get(key, key == "enabled")
        if not isinstance(v, bool):
            raise ValueError(f"{w}: {key} must be true or false")
        setattr(s, key, v)
    s.approved_stages = _str_list(f"{w}: approved_stages", d.get("approved_stages") or [])
    return s


def load_servers(cfg: Any) -> dict[str, Server]:
    """The `mcp.servers` mapping (name -> definition dict; None = none) -> validated servers."""
    if cfg is None:
        return {}
    if not isinstance(cfg, dict):
        raise ValueError("mcp.servers must be a mapping of server name to definition")
    return {str(n): validate_server(n, d) for n, d in cfg.items()}


def parse_uses(where: str, raw: Any) -> list[Use]:
    """A stage's `mcp:` value (server names or {server, allow, deny} mappings) -> `Use` list."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError(f"{where}: mcp must be a list of server names")
    out: list[Use] = []
    for item in raw:
        if isinstance(item, str):
            out.append(Use(item))
            continue
        if not isinstance(item, dict) or not isinstance(item.get("server"), str):
            raise ValueError(f"{where}: each mcp entry is a server name or a mapping with `server`")
        extra = set(item) - {"server", "allow", "deny"}
        if extra:
            raise ValueError(f"{where}: mcp entry {item['server']!r}: unknown keys {', '.join(sorted(map(str, extra)))}")
        u = Use(item["server"])
        for key in ("allow", "deny"):
            tools = _str_list(f"{where}: mcp entry {u.server!r}: {key}", item.get(key) or [])
            for t in tools:
                if not TOOL_RE.match(t):
                    raise ValueError(f"{where}: mcp entry {u.server!r}: {key}: bad tool name {t!r}")
            setattr(u, key, tools)
        out.append(u)
    return out


def unknown_servers(uses: list[Use], servers: dict[str, Server]) -> list[str]:
    """Server names a stage uses that are not defined (for workflow validation)."""
    return [u.server for u in uses if u.server not in servers]


def servers_for_stage(servers: dict[str, Server], stage: Any) -> list[tuple[Server, Use]]:
    """Enabled, assigned servers of a stage (in the stage's order). A `writes_outside_repo` server needs the
    stage id in its `approved_stages`. Undefined names are skipped (workflow validation reports them)."""
    out: list[tuple[Server, Use]] = []
    seen: set[str] = set()
    for u in parse_uses(f"stage {stage.id!r}", getattr(stage, "mcp", None) or []):
        s = servers.get(u.server)
        if s is None or u.server in seen or not s.enabled:
            continue
        if s.writes_outside_repo and stage.id not in s.approved_stages:
            continue
        seen.add(u.server)
        out.append((s, u))
    return out


def _entry(s: Server) -> dict:
    if s.transport == "stdio":
        e: dict[str, Any] = {"type": "stdio", "command": s.command, "args": list(s.args)}
    else:
        e = {"type": s.transport, "url": s.url}
        headers = {**s.headers, **{h: f"${{{n}}}" for h, n in s.secret_headers.items()}}
        if headers:
            e["headers"] = headers
    env = {**s.env, **{n: f"${{{n}}}" for n in s.secret_env}}
    if env:
        e["env"] = env
    return e


def build_config(servers: dict[str, Server], stage: Any) -> dict:
    """The `--mcp-config` document for a stage; `{}` when no server applies (the caller omits the flag)."""
    chosen = servers_for_stage(servers, stage)
    return {"mcpServers": {s.name: _entry(s) for s, _ in chosen}} if chosen else {}


def secret_names(servers: dict[str, Server], stage: Any) -> list[str]:
    """Variable names the stage's servers need (sorted, unique) so the caller can pass them into the run."""
    names: set[str] = set()
    for s, _ in servers_for_stage(servers, stage):
        names.update(s.secret_env)
        names.update(s.secret_headers.values())
    return sorted(names)


def tool_rules(servers: dict[str, Server], stage: Any) -> dict[str, list[str]]:
    """Permission rules: `allow` = `mcp__<server>__<tool>` per allowed tool, or `mcp__<server>` (whole server)
    when no tool list is given; `deny` = one rule per denied tool."""
    allow: list[str] = []
    deny: list[str] = []
    for s, u in servers_for_stage(servers, stage):
        allow.extend(f"mcp__{s.name}__{t}" for t in u.allow) if u.allow else allow.append(f"mcp__{s.name}")
        deny.extend(f"mcp__{s.name}__{t}" for t in u.deny)
    return {"allow": allow, "deny": deny}
