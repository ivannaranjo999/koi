"""`data.remote`: how koi fetches a copy of data that lives on another machine (T-496). Pure, no AI, runs nothing.

The commands run on the host with the user's own keys, so only a person sets them, in the project's own file:
agents, one-click actions and the dashboard are refused (`REFUSAL`) and machine-wide defaults are ignored.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, fields
from typing import Any

KEY = "data.remote"
REFUSAL = (f"{KEY} runs commands on this machine with your own keys, so only you can set it: "
           "use `koi config edit` in a terminal")
_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,29}")  # the same rule as deploy environment names


@dataclass(frozen=True)
class RemoteData:
    name: str
    run: str  # shell command that writes files into the folder $KOI_DATA_DIR
    every_hours: int = 24
    timeout_min: int = 15

    @property
    def line(self) -> str:
        """One readable line, e.g. `stats: every 24 h: scp host:/srv/stats.csv "$KOI_DATA_DIR"`."""
        return f"{self.name}: every {self.every_hours} h: {' '.join(self.run.split())}"


_KEYS = tuple(f.name for f in fields(RemoteData) if f.name != "name")


def _parse_source(name: Any, raw: Any) -> RemoteData:
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise ValueError(f"{KEY}: bad source name {name!r}: use lowercase letters, digits and \"-\", at most 30 "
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
    numbers = {}
    for key in ("every_hours", "timeout_min"):
        n = raw.get(key, getattr(RemoteData, key))
        if isinstance(n, bool) or not isinstance(n, int) or n < 1:
            raise ValueError(f"{where}.{key} must be a whole number of at least 1 (got {n!r})")
        numbers[key] = n
    return RemoteData(name, run.strip(), **numbers)


def parse(raw: Any) -> dict[str, RemoteData]:
    """The `data.remote` mapping -> sources in file order. ValueError names the source and key."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError(f"{KEY} must be a mapping of source name to its settings")
    return {name: _parse_source(name, source) for name, source in raw.items()}


def for_project(project: str, own: dict) -> dict[str, RemoteData]:
    """The sources in the project's own yaml (`own`), never those of the machine-wide defaults."""
    data = own.get("data")
    try:
        return parse(data.get("remote")) if isinstance(data, dict) else {}
    except ValueError as e:
        raise ValueError(f"project {project}: {e}") from None


def lines(raw: Any) -> list[str]:
    """One line per source of a raw value, for the settings lists; [] when there is none or it is invalid."""
    try:
        return [source.line for source in parse(raw).values()]
    except ValueError:
        return []
