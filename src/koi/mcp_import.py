"""Find MCP server definitions in the user's own configs so `koi create mcp --import` can offer them.

Pure parsing, stdlib only (json, tomllib): no koi state is read or written here. Only `koi create mcp --import` calls it;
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
from urllib.parse import parse_qsl, urlsplit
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


def _check_header(text: str) -> None:
    h = re.match(r"^\s*([^\s:=]+)\s*[:=]\s*(.*)$", text, re.S)
    if h and SECRET_KEY.search(h.group(1)) and h.group(2) and not _is_ref(h.group(2)):
        raise ValueError(f"secret in the arguments ({h.group(1)} header); use a header secret instead")


def _check_url(text: str) -> None:
    try:
        u = urlsplit(text)
        pairs = parse_qsl(u.query, keep_blank_values=True)
        creds = u.username or u.password
    except ValueError:
        raise ValueError("unparseable url; refusing to import it")
    if creds:
        raise ValueError("credentials inside the url; use a header or env secret instead")
    for k, v in pairs:
        if SECRET_KEY.search(k) and v and not _is_ref(v):
            raise ValueError(f"secret in the url query ({k}); use a header or env secret instead")


def _check_inline_secrets(url: str | None, args: list[str]) -> None:
    """Secrets given inside the URL or the command line cannot be moved to a secret name: refuse (ValueError).
    Over-refusing is safe (the server is skipped with a note); exotic encodings are a documented limit."""
    if url:
        _check_url(url)
    for i, a in enumerate(args):
        if "://" in a:
            _check_url(a)
        if a.startswith("-") and "=" in a:
            rest = a.split("=", 1)[1]
            if "://" in rest:
                _check_url(rest)
            if "=" in rest:
                k, v = rest.split("=", 1)
                if SECRET_KEY.search(k.strip()) and v and not _is_ref(v):
                    raise ValueError(f"secret in the arguments ({k.strip()}); use an env secret instead")
            _check_header(rest)
        m = re.match(r"^-*([^\s=:]+)\s*[=:]\s*(.*)$", a, re.S)
        if m and SECRET_KEY.search(m.group(1)) and m.group(2) and not _is_ref(m.group(2)):
            raise ValueError(f"secret in the arguments ({m.group(1)}); use an env secret instead")
        if m and m.group(1).lower() in ("header", "headers", "h"):
            _check_header(m.group(2))
        nxt = args[i + 1] if i + 1 < len(args) else ""
        if a.startswith("-") and "=" not in a and SECRET_KEY.search(a):
            if nxt and not nxt.startswith("-") and not _is_ref(nxt) and not re.fullmatch(r"[\d.]+", nxt):
                raise ValueError(f"secret in the arguments ({a}); use an env secret instead")
        if a in ("--header", "-H", "--headers"):
            _check_header(nxt)
            h = re.match(r"^\s*([^\s:=]+)\s*:\s*$", nxt)
            val = args[i + 2] if i + 2 < len(args) else ""
            if h and SECRET_KEY.search(h.group(1)) and val and not _is_ref(val):
                raise ValueError(f"secret in the arguments ({h.group(1)} header); use a header secret instead")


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
    _check_inline_secrets(d.get("url"), d.get("args", []))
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
