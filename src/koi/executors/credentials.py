"""Which credentials a run of a tool gets (one responsibility, shared by the engine and both runners).

Secrets are passed by NAME (the runner copies the value from its own environment, never on a command line).
Login files (codex `auth.json`) are mounted or symlinked read-only into the run's HOME; contents are never read.
"""

from __future__ import annotations

import os
from pathlib import Path


def secret_env(tool: str, billing_mode: str) -> list[str]:
    """Names of the secret environment variables a run of `tool` receives."""
    if tool == "claude":
        return ["ANTHROPIC_API_KEY"] if billing_mode == "api" else ["CLAUDE_CODE_OAUTH_TOKEN"]
    if tool == "codex":
        return ["OPENAI_API_KEY"]
    return []


def login_help(tool: str, billing_mode: str, env_files: str) -> tuple[str, str]:
    """(what a run of `tool` could not log in to, what the person does about it), for messages."""
    who = "Claude" if tool == "claude" else f"the agent tool ({tool})"
    names = secret_env(tool, billing_mode)
    if not names:
        return who, f"Check the login of {tool}"
    need = names[0]
    if need == "CLAUDE_CODE_OAUTH_TOKEN":
        need += " (run `claude setup-token`)"
    elif tool == "codex":
        need += " (or run `codex login`)"
    return who, f"Add {need} to {env_files}"


def auth_files(tool: str) -> list[tuple[Path, str]]:
    """Existing host login files of `tool` as (host path, path relative to the run's HOME)."""
    if tool != "codex":
        return []
    home = os.environ.get("CODEX_HOME")
    host = (Path(home) if home else Path(os.environ.get("HOME") or Path.home()) / ".codex") / "auth.json"
    return [(host, ".codex/auth.json")] if host.is_file() else []


def has_credential(tool: str, cfg) -> bool:
    """True when a secret of the tool is set (`cfg.secret`) or its login file exists on the host."""
    billing = getattr(getattr(cfg, "billing", None), "mode", "subscription")
    return any(cfg.secret(n) for n in secret_env(tool, billing)) or bool(auth_files(tool))
