"""What `runner.mounts_rw`, a setting koi no longer has, means for the `rw` entries of `runner.mounts` (pure; temporary,
like `removed_settings.py`, its only caller).

`rw` in the project's own file is now enough for a writable original. An old file may hold `rw` entries that koi mounted
read-only because `mounts_rw` was missing, so they become `ro`: nothing gets writable by an update. A file without the
key looks the same whether it is old or was cleaned already; `checked` tells them apart."""

from __future__ import annotations

from typing import Any

KEY, MOUNTS = "mounts_rw", "mounts"
KEEP = object()  # `runner.mounts` stays as the file has it


def _runner(data: Any) -> dict:
    runner = data.get("runner") if isinstance(data, dict) else None
    return runner if isinstance(runner, dict) else {}


def _is_rw(entry: Any) -> bool:
    return isinstance(entry, dict) and entry.get("mode") == "rw"


def _rw(runner: dict) -> list[str]:
    value = runner.get(MOUNTS)
    return [str(e.get("path")) for e in value if _is_rw(e)] if isinstance(value, list) else []


def move(own: Any, defaults: Any, checked: bool) -> tuple[Any, str] | None:
    """(the file's new `runner.mounts` or KEEP, what to tell the person), None when nothing changes. `own`: a project
    file; `defaults`: the machine-wide ones; `checked`: this step has been through the file already."""
    runner = _runner(own)
    paths = _rw(runner)
    if runner.get(KEY) is True:  # also `yes` and `on`: YAML reads them as true
        lost = [] if MOUNTS in runner else _rw(_runner(defaults))
        return KEEP, (f"runner.{KEY} was true, but `rw` from `defaults:` in koi.yaml is now always mounted read-only: "
                      f"{', '.join(lost)} (to let agents write there, list it in runner.mounts of this project)"
                      if lost else "")
    if paths and (KEY in runner or not checked):
        mounts = [{**e, "mode": "ro"} if _is_rw(e) else e for e in runner[MOUNTS]]
        return mounts, (f"runner.mounts: {', '.join(paths)} was rw without runner.{KEY}: true, which koi mounted "
                        "read-only, now ro (from now on rw alone lets agents change the original)")
    return (KEEP, "") if KEY in runner else None
