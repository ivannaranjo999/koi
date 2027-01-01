"""What the removed `fallback_stages` means for `fallback_tool` (pure; temporary, like `removed_settings.py`, its only
caller). A set `fallback_tool` now lets every agent stage fall back. Without `fallback_stages` none did, so a file that
only names the tool changes too, and koi says so once."""

from __future__ import annotations

import json
from typing import Any

from koi import fixed_values, workflow

STAGES, TOOL = "fallback_stages", "fallback_tool"


def _agent_stages(raw: Any) -> set[str] | None:
    try:
        stages = workflow.parse_workflow(raw).stages
    except (ValueError, TypeError, AttributeError):  # loading the project reports it
        return None
    return {s.id for s in stages if s.kind == "agent" and s.tool != "command" and not s.command}


def lost(own: Any, defaults: Any, *, first: bool, at: str = "") -> str:
    """What to tell the person, "" when nothing changes for them. `own`: a project file, or `defaults:` of koi.yaml;
    `defaults`: the machine-wide ones, for a project file; `first`: this step has not been through the file yet; `at`:
    where `own` is, for the text."""
    own, defaults = (x if isinstance(x, dict) else {} for x in (own, defaults))
    if STAGES not in own and not (first and (TOOL in own or STAGES not in defaults)):
        return ""  # nothing new, or the line about koi.yaml says it
    both = {**defaults, **own}
    tool, stages, now = both.get(TOOL), both.get(STAGES) or [], _agent_stages(both.get("workflow"))
    if not tool or now is not None and isinstance(stages, list) and now <= {str(s) for s in stages}:
        return ""
    was = json.dumps(stages, default=str) if stages else "empty"
    return (f"{at}{STAGES} was {was}, now every agent stage may run on {tool} while the main tool waits for its usage "
            f"limit (only {fixed_values.FALLBACK_MAX_COMPLEXITY} tickets, never sensitive ones; "
            f'`{TOOL}: ""` turns it off)')
