"""What the Summary needs beyond the board: the tickets finished today, each with its first proof picture."""

from __future__ import annotations

from urllib.parse import quote

from koi import paths, proof
from koi.board import now_str
from koi.web.common import _iso_local

MAX_DONE = 12


def _first_picture(project: str, tid: str) -> str | None:
    for run in proof.index(paths.proofs_dir(project) / tid):
        for f in run["files"]:
            if f.get("kind") == "image":
                return f"/api/projects/{quote(project)}/tickets/{quote(tid)}/proof/{quote(str(f['stored']))}"
    return None


def done_today(project: str, tickets) -> list[dict]:
    """Done tickets last changed today (the host's day), newest first; `at` is an ISO time with its zone."""
    today = now_str()[:10]
    done = [(str(t.meta.get("updated") or ""), t) for t in tickets if t.status == "done"]
    done = sorted(((at, t) for at, t in done if at.startswith(today)), key=lambda x: x[0], reverse=True)
    return [{"id": t.id, "title": t.title, "at": _iso_local(at), "shot": _first_picture(project, t.id)}
            for at, t in done[:MAX_DONE]]
