"""Secrets: their names, the .env files and which source wins.

Precedence: the real environment, then config/projects/<n>.env, then config/secrets.env. `_from_files` is live state:
read and patch it here.
"""

from __future__ import annotations

import os
from pathlib import Path

from koi import local_ai, old_settings, paths

# Secrets are only ever read from the environment or koi's .env files (see load_secrets).
SECRET_NAMES = ("ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN", "OPENAI_API_KEY", "COPILOT_GITHUB_TOKEN", "GEMINI_API_KEY",
                local_ai.KEY_ENV, "GITHUB_TOKEN")
# Per-project secrets kept only on Config, never put into the shared process environment.
PROJECT_ONLY_SECRETS = ("GITHUB_TOKEN",)

# Values koi itself put into os.environ from .env files, so they are not mistaken for the real environment.
_from_files: dict[str, str] = {}


def read_dotenv(path: Path) -> dict[str, str]:
    """KEY=VALUE lines of a .env file; comments and empty `KEY=` placeholders are skipped."""
    if not path.exists():
        return {}
    return parse_dotenv(path.read_text())


def parse_dotenv(text: str) -> dict[str, str]:
    """The KEY=VALUE pairs of .env text, exactly as read_dotenv reads a file."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip().removeprefix("export ").strip()
        value = value.strip().strip('"').strip("'")
        if value:  # an empty `KEY=` placeholder must not set an empty variable
            out[key] = value
    return out


def load_dotenv(path: Path, skip: tuple[str, ...] = ()) -> dict[str, str]:
    """Minimal .env loader into os.environ; never overrides variables already set. Returns the file's values."""
    values = read_dotenv(path)
    for key, value in values.items():
        if key not in skip and key not in os.environ:
            os.environ[key] = value
            _from_files[key] = value
    return values


def from_files(project: str, names: list[str]) -> dict[str, str]:
    """{name: value} of any names, only from the two files: what a person's shell has is not there for a rebuild by the
    running koi. Changes no environment; a name without a value is left out."""
    found = {**read_dotenv(paths.secrets_env()), **read_dotenv(paths.project_env(project))}
    return {name: found[name] for name in names if name in found}


def _real_env(key: str) -> str | None:
    value = os.environ.get(key)
    return value if value and _from_files.get(key) != value else None


def load_secrets(name: str) -> dict[str, str]:
    """Resolve secrets for one project: real environment, then config/projects/<n>.env, then config/secrets.env.

    Both files are also loaded into os.environ (setdefault; one supervisor serves several projects), except
    PROJECT_ONLY_SECRETS from the project file, which stay on the Config so they cannot leak to another project.
    """
    project = load_dotenv(paths.project_env(name), skip=PROJECT_ONLY_SECRETS)
    shared = load_dotenv(paths.secrets_env())
    old_settings.forget_secret()
    out = {}
    for key in SECRET_NAMES:
        value = _real_env(key) or project.get(key) or shared.get(key)
        if value:
            out[key] = value
    return out
