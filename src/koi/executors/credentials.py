"""Which credentials a run of a tool gets (one responsibility, shared by the engine and both runners).

Secrets are passed by NAME (the runner copies the value from its own environment, never on a command line).
Login files (codex `auth.json`, gemini `oauth_creds.json`) are mounted or symlinked read-only into the run's HOME; contents are never read.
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
    if tool == "copilot":  # never koi's GITHUB_TOKEN: it has rights on the repository
        return ["COPILOT_GITHUB_TOKEN"]
    if tool == "gemini":
        return ["GEMINI_API_KEY"]
    return []


# tool -> variables `host_settings` names
HOST_SETTINGS = {
    "copilot": ("COPILOT_HOME", "COPILOT_ALLOW_ALL", "GH_TOKEN"),
    "gemini": ("GOOGLE_API_KEY", "GOOGLE_GENAI_USE_VERTEXAI", "GOOGLE_GENAI_USE_GCA", "GEMINI_CLI_HOME", "GEMINI_SYSTEM_MD"),
}


def host_settings(tool: str) -> tuple[str, ...]:
    """Variables of your own shell that would change a run's login, prompt or permissions; the local runner drops them."""
    return HOST_SETTINGS.get(tool, ())


# the command that logs a tool in on this machine (copilot has none koi can use: its login is not
# a file to pass on; gemini has no login command, it asks when it starts)
LOGIN_COMMAND = {"claude": "claude setup-token", "codex": "codex login"}
COPILOT_TOKEN = "a fine-grained GitHub token with the permission \"Copilot Requests\""
GEMINI_LOGIN = "run `gemini` once on this machine and choose Login with Google"


def login_help(tool: str, billing_mode: str, env_files: str) -> tuple[str, str]:
    """(what a run of `tool` could not log in to, what the person does about it), for messages."""
    who = "Claude" if tool == "claude" else f"the agent tool ({tool})"
    names = secret_env(tool, billing_mode)
    if not names:
        return who, f"Check the login of {tool}"
    need = names[0]
    if need == "CLAUDE_CODE_OAUTH_TOKEN":
        need += f" (run `{LOGIN_COMMAND[tool]}`)"
    elif tool == "copilot":
        need += f" ({COPILOT_TOKEN})"
    elif tool == "codex":
        need += f" (or run `{LOGIN_COMMAND[tool]}`)"
    elif tool == "gemini":
        need += f" (or {GEMINI_LOGIN})"
    return who, f"Add {need} to {env_files}"


def login_steps(tool: str, billing_mode: str, env_file: str, local=None,
                machine_wide: bool = False) -> str:
    """The one step that gives `tool` its login, for NEXT STEPS and `koi doctor`. `local` is the project's `local:` config: `local-ai`
    has a server and a model instead of a login; `machine_wide` changes them for every project (there may be none yet).
    Names variables, never values."""
    if tool == "claude":
        (var,) = secret_env(tool, billing_mode)
        how = "Get an API key from console.anthropic.com" if billing_mode == "api" else f"Run `{LOGIN_COMMAND[tool]}`"
        return f"{how}, then paste it after {var}= in {env_file}"
    if tool == "codex":
        (var,) = secret_env(tool, billing_mode)
        return f"Log in to Codex: run `{LOGIN_COMMAND[tool]}` on this machine, or add {var}=... to {env_file}"
    if tool == "copilot":
        (var,) = secret_env(tool, billing_mode)
        return f"Log in to GitHub Copilot: create {COPILOT_TOKEN}, then add {var}=... to {env_file}"
    if tool == "gemini":
        (var,) = secret_env(tool, billing_mode)
        return f"Log in to Gemini: add {var}=... to {env_file}, or {GEMINI_LOGIN}"
    if tool == "local-ai":
        url, model = (f" ({v})" if v else "" for v in (getattr(local, "base_url", ""), getattr(local, "model", "")))
        level = " --global" if machine_wide else ""
        return (f"Start your model server (Ollama: `ollama serve`) and check its address{url} and model{model}; change "
                f"them with `koi config set local.base_url URL{level}` and `koi config set local.model NAME{level}`")
    from koi import executors
    try:
        env = executors.get(tool).needs.env
    except executors.UnknownExecutorError:
        env = ()
    if not env:
        return f"Check the login of {tool}"
    return f"Log in to {tool}: add " + ", ".join(f"{n}=..." for n in env) + f" to {env_file}"


def auth_files(tool: str) -> list[tuple[Path, str]]:
    """Existing host login files of `tool` as (host path, path relative to the run's HOME)."""
    home = Path(os.environ.get("HOME") or Path.home())
    if tool == "codex":
        host, rel = Path(os.environ.get("CODEX_HOME") or home / ".codex") / "auth.json", ".codex/auth.json"
    elif tool == "gemini":  # only the login: the person's settings.json does not apply to a run
        rel = ".gemini/oauth_creds.json"
        host = home / rel
    else:
        return []
    return [(host, rel)] if host.is_file() else []


def has_credential(tool: str, cfg) -> bool:
    """True when a secret of the tool is set (`cfg.secret`) or its login file exists on the host."""
    billing = getattr(getattr(cfg, "billing", None), "mode", "subscription")
    return any(cfg.secret(n) for n in secret_env(tool, billing)) or bool(auth_files(tool))
