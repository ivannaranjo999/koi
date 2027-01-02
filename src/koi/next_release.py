"""What goes into the next release and which version it gets. Read-only: shared by the release itself
(`engine_parts/releasing.py`) and its preview in `koi get release`, so both say the same number."""

from __future__ import annotations

import re
from pathlib import Path

from koi import gitcore, gitops, release, textfile
from koi.board import Board, BrokenTicketError, Ticket

MAX_COMMIT_LINES = 200  # notes of a project without a changelog: they go into a tag message
KOI_SUBJECT = re.compile(r"^T-\d+: | [(]merged by koi[)]$")


def ticket_or_none(board: Board, tid: str) -> Ticket | None:
    try:
        return board.get(tid)
    except (KeyError, BrokenTicketError):
        return None


def with_merged(board: Board, repo: Path, tip: str, since: str | None, ids: list[str]) -> list[str]:
    """`ids` (the stored list) plus the done tickets git says are merged since `since` but the list lost."""
    out = list(ids)
    for tid in gitops.merged_ticket_ids(repo, tip, since):
        t = ticket_or_none(board, tid)
        if t and t.status == "done" and tid not in out:
            out.append(tid)
    return out


def generated_lines(board: Board, ids: list[str], repo: Path, work: str, since: str | None) -> list[str]:
    """Changelog lines koi writes itself: the merged tickets' titles; with `since` or `work` commits but no
    ticket, the commit subjects (merge commits left out)."""
    tickets = [t for t in (ticket_or_none(board, i) for i in ids) if t]
    if tickets:
        return [f"- {t.title} ({t.id})" for t in tickets]
    rng = f"{since}..{work}" if since else work
    subjects = gitops.git("log", "--no-merges", "--format=%s", rng, cwd=repo, check=False).splitlines()
    lines = ["- " + KOI_SUBJECT.sub("", s) for s in subjects if s.strip()]
    if len(lines) > MAX_COMMIT_LINES:
        lines = lines[:MAX_COMMIT_LINES] + [f"- … and {len(lines) - MAX_COMMIT_LINES} earlier commits"]
    return lines


def planned_changelog(board: Board, repo: Path, tip: str, since: str | None, ids: list[str], text: str,
                      tag_text: str, has_changelog: bool) -> tuple[str, list[str], list[str]]:
    """The changelog the release rolls: late lines moved back under Unreleased, and koi's own lines when it has
    none. Returns (text, moved lines, generated lines)."""
    text, moved = release.repair_changelog(text, tag_text)
    generated: list[str] = []
    if not release.unreleased_lines(text):  # merged without a changelog line: use the titles
        if has_changelog:
            generated = [f"- {t.title} ({t.id})" for t in (ticket_or_none(board, i) for i in ids) if t]
        else:
            generated = generated_lines(board, ids, repo, tip, since)
        if generated:
            text = release.add_unreleased(text, generated)
    return text, moved, generated


def tag_changelog(repo: Path, last: str | None, has_changelog: bool) -> str:
    """CHANGELOG.md at the last release tag ("" without one)."""
    tagged = gitcore.file_at(repo, f"refs/tags/{last}", "CHANGELOG.md") if last and has_changelog else None
    return textfile.decode(tagged or b"")


def ticket_kinds(cfg, board: Board, ids: list[str]) -> list[str] | None:
    """The kinds that decide the version with `git.version_scheme: linux`, else None (the changelog decides).
    A part of a split feature counts as a feature; only done tickets count."""
    if cfg.git.version_scheme != "linux":
        return None
    kinds = []
    for tid in ids:
        t = ticket_or_none(board, tid)
        if not t or t.status != "done":
            continue
        kind, up, seen = t.kind, t, {t.id}
        while kind != "feature" and (pid := str(up.meta.get("parent") or "")):
            up = ticket_or_none(board, pid)
            if not up or up.id in seen:
                break
            seen.add(up.id)
            if up.kind == "feature":
                kind = "feature"
        kinds.append(kind)
    return kinds


def preview(cfg, board: Board, ids: list[str]) -> str | None:
    """The version (without `v`) a release would get now; None when there is nothing to release.
    GitError when the repository cannot be read."""
    repo, g = cfg.repo, cfg.git
    tip = gitcore.base_ref(repo, g.remote, g.work_branch)
    last = gitops.last_tag(repo)
    if g.work_branch != g.release_branch:
        since = gitcore.base_ref(repo, g.remote, g.release_branch)
    else:
        since = f"refs/tags/{last}" if last else None
    if since and not gitops.unreleased_commits(repo, tip, since):
        return None
    ids = with_merged(board, repo, tip, since, ids)
    blob = gitcore.file_at(repo, tip, "CHANGELOG.md")
    has_changelog = blob is not None
    text, _, _ = planned_changelog(board, repo, tip, since, ids, textfile.decode(blob or b""),
                                   tag_changelog(repo, last, has_changelog), has_changelog)
    if not release.unreleased_lines(text):
        return None
    return release.next_version(text, last, kinds=ticket_kinds(cfg, board, ids))
