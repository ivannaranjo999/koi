"""Save what a finished run read from the brain and the code. Bookkeeping only: an error here becomes an event and
never stops or fails a run."""

from __future__ import annotations

from pathlib import Path

from koi import brain_usage


def ended(store, run, workdir: Path) -> None:
    """Only claude's transcript says what a tool gave back; other tools record nothing."""
    try:
        if run["tool"] != "claude":
            return
        got = brain_usage.parse(workdir / "out" / "stream.jsonl", workdir)
        if got:
            store.add_brain_run(run["id"], got.brain_tokens, got.code_tokens, got.notes)
    except Exception as e:  # noqa: BLE001
        store.event("brain_usage_error", f"run {run['id']}: {e}", run["ticket_id"])
