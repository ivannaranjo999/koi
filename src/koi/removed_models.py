"""Removed `models.*` sections: what each cell of an old `models.routing`, `models.effort` or `models.learning`
loses (pure). Their rows are in `removed_settings.py`, and like that module this one is temporary."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

from koi import effort, fixed_values, quality_bias, role_defaults

_SIZES = ("small", "medium", "large")


def _models(raw: Any, machine: bool) -> dict:
    data = raw.get("defaults") if machine and isinstance(raw, dict) else raw
    models = data.get("models") if isinstance(data, dict) else None
    return models if isinstance(models, dict) else {}


def bias_of(raw: Any, above: Any, machine: bool) -> str:
    """The `models.quality_bias` in force for one file: its own, else koi.yaml's, else the default."""
    for models in (_models(raw, machine), _models(above, True)):
        if models.get("quality_bias") in quality_bias.BIASES:
            return models["quality_bias"]
    return quality_bias.DEFAULT


def _cells(value: Any) -> Iterator[tuple[str, str, Any]]:
    for role, row in (value.items() if isinstance(value, dict) else ()):
        for size, cell in (row.items() if isinstance(row, dict) else ()):
            yield str(role), str(size), cell


def _said(key: str, old: Any, now: Any, where: str = "") -> str:
    return f"{key} was {json.dumps(old, default=str)}, now {json.dumps(now)}{where}"


def routing(key: str, value: Any, bias: str) -> list[str]:
    """Cells that gave another tier than `quality_bias` on the built-in table gives now, for normal or sensitive
    tickets (which never start below medium)."""
    out = []
    for role, size, cell in _cells(value):
        if cell not in _SIZES or size not in _SIZES:
            continue
        built_in = role_defaults._default_routing().get(role, {}).get(size, "medium")
        normal, sensitive = (quality_bias.STRONGEST if quality_bias.lifted(bias, role, size, risk) else built_in
                             for risk in ("normal", quality_bias.SENSITIVE))
        at_least_medium = max("medium", sensitive, key=_SIZES.index)
        if cell != normal:
            out.append(_said(f"{key}.{role}.{size}", cell, normal))
        elif max("medium", cell, key=_SIZES.index) != at_least_medium:
            out.append(_said(f"{key}.{role}.{size}", cell, at_least_medium, " for sensitive tickets"))
    return out


def efforts(key: str, value: Any, bias: str) -> list[str]:
    table = effort.default_table()
    out = []
    for role, size, level in _cells(value):
        now = table.get(role, {}).get(size, effort.DEFAULT)
        if level in effort.LEVELS and level != now:
            out.append(_said(f"{key}.{role}.{size}", level, now))
    return out


def learning(key: str, value: Any, bias: str) -> list[str]:
    now = {"enabled": True, "max_worse": fixed_values.LEARN_MAX_WORSE, "min_samples": fixed_values.LEARN_MIN_SAMPLES,
           "explore_rate": fixed_values.LEARN_EXPLORE_RATE, "half_life_days": fixed_values.LEARN_HALF_LIFE_DAYS,
           "damage_weight": fixed_values.LEARN_DAMAGE_WEIGHT}
    return [_said(f"{key}.{name}", old, now[name]) for name, old in (value.items() if isinstance(value, dict) else ())
            if name in now and old is not None and old != now[name]]
