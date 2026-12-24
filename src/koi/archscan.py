"""Starting points for an architecture review: changed files, growing files and functions that look built twice.

No AI: git and `ast` only. It reads tracked files at a revision, never writes and never raises for a file it cannot
read or parse. The result is a list of hints; whoever reads it judges. `archtwins.py` compares the functions."""
from __future__ import annotations

import re
import subprocess
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from koi import archtwins, codesize
from koi.config import CodeConfig

CODE_EXTS = (".py", *archtwins.JS_EXTS, ".vue", ".svelte", ".css", ".scss", ".sh", ".go", ".rs", ".java", ".kt",
             ".swift", ".c", ".h", ".cc", ".cpp", ".hpp", ".cs", ".rb", ".php", ".scala", ".lua", ".dart", ".ex",
             ".sql")
TEST_DIRS = {"tests", "test", "__tests__", "testdata"}
GENERATED = re.compile(rb"@generated|code generated .*do not edit", re.I)
HISTORY_DAYS = 7  # how far back to look without a usable `since_sha`


@dataclass
class Hot:
    path: str
    commits: int
    added: int
    lines: int


# --- git -----------------------------------------------------------------------------------------------------------

def _git(repo, *args: str, stdin: bytes | None = None) -> bytes:
    """Output of a read-only git command, empty when it fails."""
    try:
        p = subprocess.run(["git", "-c", "core.quotePath=false", *args], cwd=repo, input=stdin, capture_output=True,
                           timeout=60)
    except (OSError, ValueError, subprocess.SubprocessError):
        return b""
    return p.stdout if p.returncode == 0 else b""


def _commit(repo, rev: str | None) -> str:
    if not rev:
        return ""
    return _git(repo, "rev-parse", "--verify", "--quiet", "--end-of-options", rev + "^{commit}").decode().strip()


def _base(repo, since_sha: str | None, head: str) -> str:
    """The commit to compare `head` with; empty means the whole history."""
    since = _commit(repo, since_sha)
    if since:
        return _git(repo, "merge-base", since, head).decode().strip() or since
    stamp = _git(repo, "log", "-1", "--no-show-signature", "--format=%ct", head).decode().strip()
    if not stamp.isdigit():
        return ""
    return _git(repo, "rev-list", "-1", f"--before={int(stamp) - HISTORY_DAYS * 86400}", head).decode().strip()


def _code_files(repo, rev: str) -> dict[str, str]:
    """Path -> blob id of the project's own code at `rev`: no tests, no vendored or generated files."""
    defaults = CodeConfig()
    files: dict[str, str] = {}
    for entry in _git(repo, "ls-tree", "-r", "-z", rev).split(b"\0"):
        meta, _, raw = entry.partition(b"\t")
        info, path = meta.split(), raw.decode("utf-8", "replace")
        if len(info) != 3 or not info[0].startswith(b"100") or not path.endswith(CODE_EXTS):
            continue  # not a regular file (link, submodule) or not code
        parts = path.split("/")
        if (TEST_DIRS.intersection(parts[:-1]) or parts[-1] == "conftest.py"
                or codesize._match(path, (*codesize.TEST_GLOBS, *defaults.size_exclude))):
            continue
        files[path] = info[2].decode()
    skip = codesize.vendored(Path(repo), list(files))
    return {p: sha for p, sha in files.items() if p not in skip}


def _blobs(repo, files: dict[str, str]) -> dict[str, bytes]:
    """Path -> content of `files` (path -> blob id), read with one git process."""
    if not files:
        return {}
    out = _git(repo, "cat-file", "--batch", stdin="".join(f"{s}\n" for s in files.values()).encode())
    found, pos = {}, 0
    for path in files:
        end = out.find(b"\n", pos)
        if end < 0:
            break
        info, pos = out[pos:end].split(), end + 1
        if len(info) != 3:
            continue  # "<id> missing"
        size = int(info[2])
        found[path], pos = out[pos:pos + size], pos + size + 1
    return {p: text for p, text in found.items() if not GENERATED.search(b"\n".join(text[:2000].split(b"\n")[:5]))}


# --- changed and growing files -------------------------------------------------------------------------------------

def changed(repo, since_sha: str | None, head: str) -> list[Hot]:
    """Code files changed between two commits that still exist, the most often changed first.

    Without a known `since_sha` it looks at the last 7 days before `head`."""
    top = _commit(repo, head)
    if not top:
        return []
    base = _base(repo, since_sha, top)
    log = _git(repo, "log", "--no-merges", "--no-show-signature", "--no-ext-diff", "--no-renames", "--numstat",
               "--format=", f"{base}..{top}" if base else top)
    commits: Counter[str] = Counter()
    added: Counter[str] = Counter()
    for line in log.decode("utf-8", "replace").split("\n"):
        cols = line.split("\t", 2)
        if len(cols) == 3:
            commits[cols[2]] += 1
            added[cols[2]] += int(cols[0]) if cols[0].isdigit() else 0
    files = {p: sha for p, sha in _code_files(repo, top).items() if p in commits}
    hot = [Hot(p, commits[p], added[p], codesize.count_lines(text)) for p, text in _blobs(repo, files).items()]
    return sorted(hot, key=lambda h: (-h.commits, -h.added, h.path))


def growing(repo, since_sha: str | None, head: str, cfg_code) -> list[codesize.Finding]:
    """Files that grew and are over, or within 10 % of, their line limit; the fullest first."""
    top = _commit(repo, head)
    if not top:
        return []
    base = _base(repo, since_sha, top)
    before = _code_files(repo, base) if base else {}
    now = {p: sha for p, sha in _code_files(repo, top).items() if before.get(p) != sha}
    old = _blobs(repo, {p: before[p] for p in now if p in before})
    found = []
    for path, text in _blobs(repo, now).items():
        limit, lines, was = codesize.limit_for(path, cfg_code), codesize.count_lines(text), codesize.count_lines(
            old.get(path))
        if limit and lines > was and lines >= 0.9 * limit:
            found.append(codesize.Finding(path, was, lines, limit, was <= limit < lines))
    return sorted(found, key=lambda f: (-f.new / f.limit, f.path))


def twins(repo, head: str, focus=()) -> list[archtwins.Twin]:
    """Pairs of functions at `head` that probably do the same thing, pairs with a file of `focus` first."""
    top = _commit(repo, head)
    files = _code_files(repo, top) if top else {}
    files = {p: sha for p, sha in files.items() if p.endswith((".py", *archtwins.JS_EXTS))}
    return archtwins.find([f for path, text in _blobs(repo, files).items() for f in archtwins.functions(path, text)],
                          focus)


# --- report --------------------------------------------------------------------------------------------------------

def _share(sizes: list[int], room: int) -> list[int]:
    """How many lines each list may use: an equal part, and what one leaves over goes to the others."""
    given = [0] * len(sizes)
    while room > 0 and any(g < s for g, s in zip(given, sizes)):
        for i, size in enumerate(sizes):
            if given[i] < size and room > 0:
                given[i] += 1
                room -= 1
    return given


def report(repo, since_sha: str | None, head: str, cfg_code, max_lines: int = 200) -> str:
    """The three lists as markdown, at most `max_lines` lines: paths and line numbers, no code."""
    hot = changed(repo, since_sha, head)
    sections = [
        ("Changed most", [f"- `{h.path}`: {h.commits} commits, +{h.added} lines, {h.lines} lines now" for h in hot]),
        ("Growing towards or past the size limit",
         [f"- `{f.path}`: {f.old} → {f.new} lines, limit {f.limit}"
          for f in growing(repo, since_sha, head, cfg_code)]),
        ("Functions that may do the same thing",
         [f"- `{t.a.name}` ({t.a.path}:{t.a.line}) and `{t.b.name}` ({t.b.path}:{t.b.line}): {t.reason}"
          for t in twins(repo, head, [h.path for h in hot])]),
    ]
    lines = ["# Architecture scan", "", "Hints from git and the syntax tree, not findings: open the code and judge."]
    room = max_lines - len(lines) - 4 * len(sections)  # blank, title, blank and "more" line of each section
    for (title, items), n in zip(sections, _share([len(items) for _, items in sections], room)):
        lines += ["", f"## {title}", "", *(items[:n] if items else ["None."])]
        if n < len(items):
            lines.append(f"({len(items) - n} more left out)")
    return "\n".join(lines[:max(0, max_lines)]) + "\n"
