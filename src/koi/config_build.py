"""Build one config dataclass from its yaml mapping; shared by config.py and config_models.py."""

from __future__ import annotations

from dataclasses import fields
from typing import Any


def build(cls, data: dict[str, Any] | None):
    data = data or {}
    known = {f.name for f in fields(cls) if f.init}
    unknown = set(data) - known
    if unknown:
        raise ValueError(f"unknown {cls.__name__} keys: {', '.join(sorted(unknown))}")
    return cls(**data)
