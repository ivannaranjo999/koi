"""Projects that disappear while koi runs: their settings or their repository were deleted, moved or unmounted.

koi leaves such a project out and goes on with the others; it joins again when both are back."""

from __future__ import annotations

import sys

from koi import config as config_mod, run_recovery, shared_budget


def why(name: str, repo) -> str | None:
    """Why this project cannot run now, or None."""
    if not config_mod.exists(name):
        return "its settings are gone"
    return None if repo.is_dir() else f"its repository is gone ({repo})"


def _stop_agents(e, then=lambda run: None) -> None:
    """Stop every running agent of the project; `then(run)` follows each one."""
    for run in e.store.active_runs():
        if run["handle"]:
            e.runner.stop(run["handle"])
        then(run)


def end_runs(e) -> None:
    """Stop the agents of a project whose settings are gone (`koi delete project`). Unlike a normal stop nothing is
    brought into the repository: koi does not write to the repository of a project it was told to forget. What an
    agent had not handed over stays in its run folder."""
    _stop_agents(e, lambda run: run_recovery.end_interrupted(
        e, run, "project removed", "was stopped: koi no longer has this project"))


def drop(sup) -> None:
    """Stop and forget every project of `sup` that is gone. Its own files may be gone too, so nothing here may raise."""
    for name, e in list(sup.engines.items()):
        reason = why(name, e.cfg.repo)
        if reason is None:
            continue
        gone_settings = not config_mod.exists(name)
        stop = (lambda e=e: end_runs(e), e.stop_background) if gone_settings else \
            (lambda e=e: _stop_agents(e), e.shutdown)
        for step in stop:
            try:
                step()
            except Exception as err:
                print(f"[koi] {name}: while leaving: {type(err).__name__}: {err}", file=sys.stderr, flush=True)
        del sup.engines[name]
        shared_budget.left(sup, name)
        print(f"[koi] {name}: left out, {reason}; the other projects go on", file=sys.stderr, flush=True)
