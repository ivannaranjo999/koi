"""`commands.deploy`: how koi deploys each environment of a project (T-460). Pure, no AI, runs nothing.

The commands run on the host with the user's own keys, so only a person sets them, in the project's own file:
agents, one-click actions and the dashboard are refused (`REFUSAL`) and machine-wide defaults are ignored.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, fields
from typing import Any

KEY = "commands.deploy"
AFTER = ("merge", "release", "manual")
REFUSAL = (f"{KEY} runs commands on this machine with your own keys, so only you can set it: "
           "use `koi config edit` in a terminal")
_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,29}")


@dataclass(frozen=True)
class DeployEnv:
    name: str
    run: str
    after: str = "manual"
    health: str = ""  # shell command, exit 0 = healthy; empty = no health check
    health_wait_s: int = 60
    timeout_min: int = 15

    @property
    def when(self) -> str:
        return "manual" if self.after == "manual" else f"after {self.after}"

    @property
    def line(self) -> str:
        """One readable line, e.g. `dev: after merge: ssh host deploy.sh dev`."""
        return f"{self.name}: {self.when}: {' '.join(self.run.split())}"


_KEYS = tuple(f.name for f in fields(DeployEnv) if f.name != "name")


def _parse_env(name: Any, raw: Any) -> DeployEnv:
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise ValueError(f"{KEY}: bad environment name {name!r}: use lowercase letters, digits and \"-\", at most 30 "
                         "characters, starting with a letter or digit (quote a name that is only digits)")
    where = f"{KEY}.{name}"
    if not isinstance(raw, dict):
        raise ValueError(f"{where} must be a mapping with at least `run`")
    unknown = [str(k) for k in raw if k not in _KEYS]
    if unknown:
        raise ValueError(f"{where}: unknown key {', '.join(unknown)} (known: {', '.join(_KEYS)})")
    run = raw.get("run")
    if not isinstance(run, str) or not run.strip():
        raise ValueError(f"{where}.run must be a shell command (text, not empty)")
    after = raw.get("after", "manual")
    if after not in AFTER:
        raise ValueError(f"{where}.after must be one of {', '.join(AFTER)} (got {after!r})")
    health = raw.get("health")
    if health is not None and not isinstance(health, str):
        raise ValueError(f"{where}.health must be a shell command (text; quote it), not {health!r}")
    numbers = {}
    for key in ("health_wait_s", "timeout_min"):
        n = raw.get(key, getattr(DeployEnv, key))
        if isinstance(n, bool) or not isinstance(n, int) or n < 1:
            raise ValueError(f"{where}.{key} must be a whole number of at least 1 (got {n!r})")
        numbers[key] = n
    return DeployEnv(name, run.strip(), after, (health or "").strip(), **numbers)


def parse(raw: Any) -> dict[str, DeployEnv]:
    """The `commands.deploy` mapping -> environments in file order. ValueError names the environment and key."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError(f"{KEY} must be a mapping of environment name to its settings")
    return {name: _parse_env(name, env) for name, env in raw.items()}


def for_project(project: str, own: dict) -> dict[str, DeployEnv]:
    """The environments in the project's own yaml (`own`), never those of the machine-wide defaults."""
    commands = own.get("commands")
    try:
        return parse(commands.get("deploy")) if isinstance(commands, dict) else {}
    except ValueError as e:
        raise ValueError(f"project {project}: {e}") from None


def lines(raw: Any) -> list[str]:
    """One line per environment of a raw value, for the settings lists; [] when there is none or it is invalid."""
    try:
        return [env.line for env in parse(raw).values()]
    except ValueError:
        return []
