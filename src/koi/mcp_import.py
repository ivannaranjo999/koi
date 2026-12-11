"""Find MCP server definitions in the user's own configs so `koi mcp import` can offer them (T-193).

Pure parsing, stdlib only (json, tomllib): no koi state is read or written here. Only `koi mcp import` calls it;
runs never read personal configs (the engine and executors must not import this module).

Sources: the repo's `.mcp.json`, `~/.claude.json` (top-level and the repo's own `projects[...]` entry),
`~/.claude/settings.json` (all `mcpServers`) and `~/.codex/config.toml` (`[mcp_servers.*]`).

A candidate is `{name, source, server, secrets}`. `server` is a koi definition (see koi.mcp) that never holds a
secret value: values that look secret (env keys matching KEY|TOKEN|SECRET|PASSWORD, `Authorization` and similar
headers) become `secret_env` / `secret_headers` NAMES, and `secrets` maps each such variable name to the value
found, for the caller to store only after the user confirms.
"""
from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path
from typing import Any

SECRET_KEY = re.compile(r"KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|^AUTHORIZATION$", re.I)
_BAD = re.compile(r"[^a-z0-9_-]+")


def _name(raw: str) -> str:
    return _BAD.sub("-", str(raw).strip().lower()).strip("-")


def _var(*parts: str) -> str:
    v = re.sub(r"[^A-Za-z0-9]+", "_", "_".join(parts)).strip("_").upper()
    return v if v and not v[0].isdigit() else "_" + v


def _is_ref(v: str) -> bool:
    return v.startswith("${") or v.startswith("$")


def convert(name: str, raw: Any) -> tuple[dict, dict[str, str]]:
    """One foreign definition -> (koi definition without secret values, {secret variable: value}).
    Raises ValueError for a shape koi cannot represent."""
    if not isinstance(raw, dict):
        raise ValueError("not a mapping")
    d: dict[str, Any] = {}
    secrets: dict[str, str] = {}
    url = raw.get("url")
    command = raw.get("command")
    if url:
        t = str(raw.get("type") or raw.get("transport") or "http").lower()
        d["transport"] = "sse" if t == "sse" else "http"
        d["url"] = str(url)
    elif command:
        d["command"] = str(command)
        if raw.get("args"):
            d["args"] = [str(a) for a in raw["args"]]
    else:
        raise ValueError("neither command nor url")
    env = raw.get("env") or {}
    if not isinstance(env, dict):
        raise ValueError("env is not a mapping")
    plain, names = {}, []
    for k, v in env.items():
        if SECRET_KEY.search(str(k)):
            names.append(str(k))
            if v is not None and str(v) and not _is_ref(str(v)):
                secrets[str(k)] = str(v)
        else:
            plain[str(k)] = str(v)
    if plain:
        d["env"] = plain
    if names:
        d["secret_env"] = names
    headers = raw.get("headers") or raw.get("http_headers") or {}
    if headers and not isinstance(headers, dict):
        raise ValueError("headers is not a mapping")
    if headers and "url" not in d:
        raise ValueError("headers on a stdio server")
    hplain, hsecret = {}, {}
    for k, v in headers.items():
        if SECRET_KEY.search(str(k)):
            var = _var(name, str(k))
            hsecret[str(k)] = var
            if v is not None and str(v) and not _is_ref(str(v)):
                secrets[var] = str(v)
        else:
            hplain[str(k)] = str(v)
    if hplain:
        d["headers"] = hplain
    if hsecret:
        d["secret_headers"] = hsecret
    d["enabled"] = False
    return d, secrets


def _from_servers(servers: Any, source: str, notes: list[str], out: list[dict]) -> None:
    if not isinstance(servers, dict):
        notes.append(f"{source}: mcpServers is not a mapping, skipped")
        return
    for raw_name, raw in servers.items():
        name = _name(raw_name)
        try:
            if not name:
                raise ValueError("empty name")
            server, secrets = convert(name, raw)
            from koi import mcp as mcp_mod

            mcp_mod.validate_server(name, server)
        except ValueError as e:
            notes.append(f"{source}: server {raw_name!r} skipped ({e})")
            continue
        out.append({"name": name, "source": source, "server": server, "secrets": secrets})


def _load(path: Path, notes: list[str], toml: bool = False) -> Any:
    if not path.is_file():
        return None
    try:
        text = path.read_text(encoding="utf-8")
        return tomllib.loads(text) if toml else json.loads(text)
    except (OSError, ValueError) as e:  # JSONDecodeError and TOMLDecodeError are ValueErrors
        notes.append(f"{path}: cannot read ({type(e).__name__}), skipped")
        return None


def _read_file(path: Path, repo: Path, notes: list[str], label: str | None = None) -> list[dict]:
    out: list[dict] = []
    label = label or str(path)
    toml = path.suffix == ".toml"
    data = _load(path, notes, toml)
    if data is None:
        return out
    if not isinstance(data, dict):
        notes.append(f"{label}: unexpected content, skipped")
        return out
    if toml:
        _from_servers(data.get("mcp_servers") or {}, label, notes, out)
        return out
    if "mcpServers" in data:
        _from_servers(data["mcpServers"], label, notes, out)
    projects = data.get("projects")
    if isinstance(projects, dict):  # ~/.claude.json keeps per-directory servers here
        mine = projects.get(str(repo)) or projects.get(str(repo.resolve()))
        if isinstance(mine, dict) and mine.get("mcpServers"):
            _from_servers(mine["mcpServers"], f"{label} (project {repo.name})", notes, out)
    return out


def discover(repo: Path | None, home: Path, only: Path | None = None) -> tuple[list[dict], list[str]]:
    """(candidates, notes). Missing files are silent; unreadable or invalid ones add a note. `only` reads just
    that file (`.toml` = Codex style, anything else = JSON with `mcpServers`)."""
    notes: list[str] = []
    repo = Path(repo) if repo else Path.cwd()
    if only is not None:
        only = Path(only).expanduser()
        if not only.is_file():
            notes.append(f"{only}: no such file")
            return [], notes
        return _read_file(only, repo, notes), notes
    found: list[dict] = []
    found += _read_file(repo / ".mcp.json", repo, notes, ".mcp.json")
    found += _read_file(home / ".claude.json", repo, notes, "~/.claude.json")
    found += _read_file(home / ".claude" / "settings.json", repo, notes, "~/.claude/settings.json")
    found += _read_file(home / ".codex" / "config.toml", repo, notes, "~/.codex/config.toml")
    return found, notes
