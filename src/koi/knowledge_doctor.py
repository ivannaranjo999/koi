"""`koi doctor` warnings about `knowledge.sources`: refused, missing, too large, `read_first` files not found."""
from __future__ import annotations

from koi import knowledge
from koi.config import Config
from koi.doctor import Check


def _warn(detail: str, fix: str) -> Check:
    return Check("knowledge sources", False, detail, fix, required=False)


def _check_source(source: knowledge.Source) -> list[Check]:
    try:
        _root, notes, unreadable = knowledge.scan(source)
    except knowledge.Unusable as e:
        return [_warn(f"left out, {e}: {source.host}", f"fix the entry in {knowledge.KEY} or remove it")]
    out = [_warn(f"read_first file not found: {rel} in {source.host}",
                 f"fix read_first in {knowledge.KEY} (paths are relative to the source)")
           for rel in source.read_first if rel not in notes]
    if unreadable:
        out.append(_warn(f"{unreadable} file(s) or folder(s) cannot be read in {source.host}", "fix their permissions"))
    return out


def check_knowledge(cfg: Config) -> list[Check]:
    """Warnings only; nothing when no source is configured."""
    out: list[Check] = []
    try:
        for source in knowledge.normalize(cfg.knowledge.sources, cfg.repo):
            try:
                out += _check_source(source)
            except Exception as e:  # noqa: BLE001  doctor must not crash on one path
                out.append(_warn(f"{source.host} could not be checked ({type(e).__name__})", "check the path"))
    except Exception as e:  # noqa: BLE001
        out.append(_warn(f"could not be checked ({type(e).__name__})", f"check {knowledge.KEY}"))
    return out
