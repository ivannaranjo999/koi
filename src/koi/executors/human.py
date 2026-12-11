"""`tool: human` on a workflow stage: shorthand for `kind: human`. No executor and no run: the ticket waits in the
column until a person moves it, exactly like any other human stage.

Not registered in the executor registry on purpose: `human` is not a tool a run can use, so it must not be
offered as a project `tool:` or reach `executors.get`. `workflow.parse_workflow` normalises the stage with
`normalise_stage` before anything else looks at it."""

from __future__ import annotations

NAME = "human"


def normalise_stage(d: dict) -> dict:
    """A stage dict with `tool: human` turned into `kind: human` (tool cleared). Raises ValueError when the
    stage also says something a human stage cannot do: an explicit other kind, or a shell command."""
    sid = d.get("id")
    kind = d.get("kind")
    if kind not in (None, "human"):
        raise ValueError(f"workflow stage {sid}: tool human means kind human, not kind {kind}")
    if d.get("command") is not None:
        raise ValueError(f"workflow stage {sid}: tool human cannot have a command")
    out = dict(d)
    out["kind"] = "human"
    out["tool"] = None
    return out
