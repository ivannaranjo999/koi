"""Projects that disappear while koi runs: their settings or their repository were deleted, moved or unmounted.

koi leaves such a project out and goes on with the others; it joins again when both are back."""

from __future__ import annotations

import sys

from koi import config as config_mod, shared_budget


def why(name: str, repo) -> str | None:
    """Why this project cannot run now, or None."""
    if not config_mod.exists(name):
        return "its settings are gone"
    return None if repo.is_dir() else f"its repository is gone ({repo})"


def drop(sup) -> None:
    """Stop and forget every project of `sup` that is gone. Its own files may be gone too, so nothing here may raise."""
    for name, e in list(sup.engines.items()):
        reason = why(name, e.cfg.repo)
        if reason is None:
            continue
        for step in (lambda e=e: [e.runner.stop(r["handle"]) for r in e.store.active_runs() if r["handle"]], e.shutdown):
            try:
                step()
            except Exception as err:
                print(f"[koi] {name}: while leaving: {type(err).__name__}: {err}", file=sys.stderr, flush=True)
        del sup.engines[name]
        shared_budget.left(sup, name, e.cfg)
        print(f"[koi] {name}: left out, {reason}; the other projects go on", file=sys.stderr, flush=True)
