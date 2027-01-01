"""What `jobs.enabled`, a setting koi no longer has, means for `jobs.disabled` (pure; temporary, like
`removed_settings.py`, its only caller).

`enabled: false` is now the list of every job. A project's own `enabled` counted more than the machine-wide one, and each
of the two keys was inherited alone. So a project file cannot be moved alone: koi.yaml, as it was before its own keys
went, says what the project overrode."""

from __future__ import annotations

import json
from typing import Any

from koi import jobs

SECTION, OLD, NEW = "jobs", "enabled", "disabled"
KEEP = object()  # `jobs.disabled` stays as the file has it


def _names(section: dict) -> list:
    value = section.get(NEW)
    return list(value) if isinstance(value, list) else []


def _off(section: dict) -> bool:
    return OLD in section and not section[OLD]  # an empty value counted as false


def move(own: Any, above: Any, at: str = "jobs.") -> tuple[Any, str] | None:
    """(the file's new `jobs.disabled` or KEEP, what to tell the person), None when nothing moves. `own`: the `jobs`
    section of the file; `above`: the machine-wide one, for a project file; `at`: where the section is, for the text."""
    own, above = (x if isinstance(x, dict) else {} for x in (own, above))
    if _off(own) or (OLD not in own and NEW in own and _off(above)):
        names = _names(own if NEW in own else above)
        value = [*names, *(n for n in jobs.REGISTRY if n not in names)]
        if OLD not in own and value == names:
            return None
        was = f"{at}{OLD} was false" if OLD in own else f"{at}{OLD} was false in koi.yaml"
        return value, f"{was}, now {at}{NEW} names every job koi has (a new job of a later koi is not in it)"
    if OLD not in own:
        return None
    # koi.yaml may be cleaned already (this file could not be written then): its list of every job was `enabled: false`
    if NEW in own or not (_off(above) or set(jobs.REGISTRY) <= set(map(str, _names(above)))):
        return KEEP, ""
    value = _names(above) if _off(above) else []
    return value, f"{at}{OLD} was true, now {at}{NEW} is {json.dumps(value, default=str)}: the jobs stay on here"
