"""The project brain when a ticket ends: apply or settle its staged notes and record what happened as events.

The note rules are in `brain.py`. Nothing here raises: a brain problem must never block a merge.
`ops.py` re-exports every name; callers use `ops`."""

from __future__ import annotations

from koi import brain as brain_mod, brain_rules
from koi.board import CLOSED, Board
from koi.store import Store


def _brain_warnings(cfg, store: Store, tid: str) -> None:
    """Warn (event only) about broken wikilinks and notes near the line limit, except archives (koi fills
    them on purpose). Never raises."""
    try:
        parts = [f"broken link {b}" for b in brain_rules.broken_links(cfg.brain_dir)]
        for f in sorted(cfg.brain_dir.glob("*.md")):
            if not brain_rules.is_archive(f.stem) and brain_rules.size_warning(f.read_text(), cfg.brain.max_note_lines):
                parts.append(f"{f.stem} is near the {cfg.brain.max_note_lines}-line limit; koi splits it when it goes over")
        if parts:
            store.event("brain_warning", "; ".join(parts)[:1000], tid)
    except Exception as e:
        store.event("brain_error", f"brain check failed: {e}", tid)


def apply_brain(cfg, store: Store, t) -> None:
    """A ticket merged (or was marked done): apply its staged brain notes and log it. Never raises."""
    if not cfg.brain.enabled:
        return
    try:
        archived: list[str] = []
        applied = brain_mod.after_merge(cfg.brain_dir, cfg.brain_pending_dir, t.id, t.title,
                                       append_only=cfg.brain.append_only,
                                       max_lines=cfg.brain.max_note_lines, archived=archived)
        if archived:
            store.event("brain_archived", "; ".join(archived)[:1000], t.id)
        store.event("brain_applied", "brain updated" + (": " + ", ".join(applied) if applied else ""), t.id)
        _brain_warnings(cfg, store, t.id)
    except Exception as e:  # a brain problem must never block a merge
        store.event("brain_error", f"could not update brain: {e}", t.id)


def settle_brain(cfg, store: Store, t) -> None:
    """A ticket finished without its own merge (done split parent, dropped): settle its pending notes.
    Stale whole-file notes never overwrite live ones. Never raises."""
    if not cfg.brain.enabled:
        return
    try:
        archived: list[str] = []
        applied, skipped = brain_mod.settle(cfg.brain_dir, cfg.brain_pending_dir, t.id, t.title, t.status,
                                            append_only=cfg.brain.append_only,
                                            max_lines=cfg.brain.max_note_lines, archived=archived)
        if archived:
            store.event("brain_archived", "; ".join(archived)[:1000], t.id)
        store.event("brain_applied", "brain updated" + (": " + ", ".join(applied) if applied else ""), t.id)
        if skipped:
            store.event("brain_skipped", "kept newer live note: " + ", ".join(skipped), t.id)
        _brain_warnings(cfg, store, t.id)
    except Exception as e:
        store.event("brain_error", f"could not settle brain: {e}", t.id)


def settled_pending(cfg, board: Board) -> list:
    """Tickets that are done or dropped but still have a pending brain folder (never raises)."""
    root = cfg.brain_pending_dir
    try:
        names = sorted(d.name for d in root.iterdir() if d.is_dir() and not d.is_symlink())
    except OSError:
        return []
    out = []
    for name in names:
        try:
            t = board.get(name)
        except Exception:
            continue  # unknown or broken ticket: leave the folder alone
        if t.status in CLOSED:
            out.append(t)
    return out
