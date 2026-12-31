"""Cheap merge-conflict resolution at merge time (no AI here).

The engine merges a ticket branch in a scratch workspace with `gitmerge.merge_keep_conflict`. When files
conflict, `apply_rules` tries the automatic rules first:

- union files (CHANGELOG.md, `merge=union` in .gitattributes): keep both sides' lines;
- `git.conflict_rules` ({glob, command}): generated files, take the base version and rebuild it;
- docs (Markdown, reStructuredText, AsciiDoc): keep both sides' changes when they do not contradict (`docmerge`);
- lockfiles (package-lock.json, yarn.lock, poetry.lock, uv.lock, Cargo.lock): take the base version and
  regenerate it with the package manager, only if that tool is installed where commands run.

Files that remain go to the resolver agent. The helpers below build its context (only the conflict hunks
and both sides' ticket goals) and check its work afterwards. Everything here works on a workspace path and
a `run(ws, command, timeout_s) -> (exit code, output)` callable; no engine state.
"""

from __future__ import annotations

import fnmatch
import re
import shlex
import subprocess
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Callable

from koi import docmerge, gitmerge, gitops, textfile

RunFn = Callable[[Path, str, int], tuple[int, str]]

# lockfile name -> (tool that must exist, command that regenerates it from the manifest)
LOCKFILES: dict[str, tuple[str, str]] = {
    "package-lock.json": ("npm", "npm install --package-lock-only --ignore-scripts --no-audit --no-fund"),
    "yarn.lock": ("yarn", "yarn install --mode update-lockfile"),
    "poetry.lock": ("poetry", "poetry lock --no-update"),
    "uv.lock": ("uv", "uv lock"),
    "Cargo.lock": ("cargo", "cargo generate-lockfile"),
}
UNAVAILABLE = 127  # exit code of the availability check when the tool is missing
CONTEXT_LINES = 40
_START, _END = "<<<<<<<", ">>>>>>>"
_TICKET_ID = re.compile(r"^\[?(T-\d+)\b")


@dataclass
class RuleResult:
    remaining: list[str]  # files still conflicted
    applied: list[tuple[str, str]] = field(default_factory=list)  # (file, rule name)


def has_markers(text: str) -> bool:
    return any(line.startswith((_START, _END)) for line in text.splitlines())


def _stages(ws: Path, path: str) -> set[str]:
    out = gitops.git("ls-files", "-u", "--", path, cwd=ws, check=False)
    return {line.split()[2] for line in out.splitlines() if line.strip()}


def _take_base_and_run(ws: Path, path: str, command: str, run: RunFn, timeout_s: int) -> bool:
    """Take the base (ours) side of `path`, run `command`, stage the result. Restores the conflict on failure."""
    if "2" not in _stages(ws, path):
        return False  # deleted on the base side: a decision, not a rebuild
    gitops.git("checkout", "--ours", "--", path, cwd=ws)
    code, _ = run(ws, command, timeout_s)
    target = ws / path
    if code == 0 and target.is_file() and not has_markers(target.read_text(errors="replace")):
        gitops.git("add", "--", path, cwd=ws)
        return True
    gitops.git("checkout", "-m", "--", path, cwd=ws, check=False)  # back to the conflicted version
    return False


def _merge_doc(ws: Path, path: str) -> bool:
    """Merge a conflicted text document from its three index stages and stage it; False (nothing changed) when the
    two sides contradict, are not in the same encoding, or one is missing."""
    if not docmerge.is_doc(path) or _stages(ws, path) != {"1", "2", "3"}:
        return False
    sides = [subprocess.run(["git", "show", f":{n}:{path}"], cwd=ws, capture_output=True).stdout for n in (1, 2, 3)]
    codec = textfile.codec_of(*sides)
    merged = docmerge.merge(*(s.decode(codec) for s in sides)) if codec else None
    target = ws / path
    if merged is None or has_markers(merged) or target.is_symlink() or not target.is_file():
        return False
    target.write_bytes(merged.encode(codec))
    gitops.git("add", "--", path, cwd=ws)
    return True


def _rule_for(path: str, rules: list[dict[str, str]]) -> dict[str, str] | None:
    for rule in rules:
        if fnmatch.fnmatch(path, rule["glob"]) or fnmatch.fnmatch(PurePosixPath(path).name, rule["glob"]):
            return rule
    return None


def apply_rules(ws: Path, files: list[str], rules: list[dict[str, str]], run: RunFn,
                timeout_s: int = 600) -> RuleResult:
    """Resolve what the automatic rules can, in the mid-merge workspace. Never commits."""
    result = RuleResult(remaining=[])
    for path in files:
        if gitmerge.is_union_file(ws, path) and gitmerge._resolve_union(ws, [path]):
            result.applied.append((path, "union"))
            continue
        rule = _rule_for(path, rules)
        if rule and _take_base_and_run(ws, path, rule["command"], run, timeout_s):
            result.applied.append((path, f"rule: {rule['command']}"))
            continue
        if not rule and _merge_doc(ws, path):
            result.applied.append((path, "docs: both sides kept"))
            continue
        lock = LOCKFILES.get(PurePosixPath(path).name)
        if lock and not rule:
            tool, command = lock
            folder = str(PurePosixPath(path).parent)
            cd = f"cd {shlex.quote(folder)} && " if folder != "." else ""
            full = f"command -v {tool} >/dev/null 2>&1 || exit {UNAVAILABLE}; {cd}{command}"
            if _take_base_and_run(ws, path, full, run, timeout_s):
                result.applied.append((path, f"lockfile: {command}"))
                continue
        result.remaining.append(path)
    return result


# ------------------------------------------------------------ resolver context
def _conflict_regions(lines: list[str]) -> list[tuple[int, int]]:
    """(first, last) 0-based line indexes of each <<<<<<< … >>>>>>> region."""
    regions, start = [], None
    for i, line in enumerate(lines):
        if line.startswith(_START) and start is None:
            start = i
        elif line.startswith(_END) and start is not None:
            regions.append((start, i))
            start = None
    return regions


def hunks_markdown(ws: Path, files: list[str], context: int = CONTEXT_LINES) -> str:
    """The conflicted files' marker regions with `context` lines around them, numbered, as markdown."""
    parts = []
    for path in files:
        parts.append(f"## {path}\n")
        target = ws / path
        text = target.read_text(errors="replace") if target.is_file() else ""
        lines = text.splitlines()
        regions = _conflict_regions(lines)
        if not regions:
            stages = sorted(_stages(ws, path))
            parts.append("No text conflict markers (deleted on one side, renamed or binary; index stages "
                         f"{', '.join(stages) or 'none'}). Inspect it with `git status` and decide.\n")
            continue
        windows: list[list[int]] = []
        for first, last in regions:
            lo, hi = max(0, first - context), min(len(lines) - 1, last + context)
            if windows and lo <= windows[-1][1] + 1:
                windows[-1][1] = max(windows[-1][1], hi)
            else:
                windows.append([lo, hi])
        for lo, hi in windows:
            parts.append(f"Lines {lo + 1}-{hi + 1}:\n```")
            parts += [f"{n + 1:>5}  {lines[n]}" for n in range(lo, hi + 1)]
            parts.append("```\n")
    return "\n".join(parts) + "\n"


def base_ticket_ids(ws: Path, files: list[str], limit: int = 3) -> list[str]:
    """Ticket ids of the base-side commits (since the merge base) that touched the conflicted files."""
    mb = gitops.git("merge-base", "HEAD", "MERGE_HEAD", cwd=ws, check=False)
    if not mb:
        return []
    out = gitops.git("log", "--format=%s", f"{mb}..HEAD", "--", *files, cwd=ws, check=False)
    ids: list[str] = []
    for subject in out.splitlines():
        m = _TICKET_ID.match(subject.strip())
        if m and m.group(1) not in ids:
            ids.append(m.group(1))
    return ids[:limit]


def goal_sections(body: str) -> str:
    """The `## Goal` and `## Acceptance criteria` sections of a ticket body (nothing else)."""
    keep, out = False, []
    for line in body.splitlines():
        if line.startswith("## "):
            keep = line[3:].strip().lower() in ("goal", "acceptance criteria")
        if keep:
            out.append(line)
    return "\n".join(out).strip()


# --------------------------------------------------------- checking the result
def snapshot(ws: Path, conflicted: list[str]) -> dict:
    """Mid-merge state before the resolver runs: conflicted files' text and the blob of every other file
    that differs from the base. `extra_changes` compares the resolver's commit with it."""
    conflicted_text = {}
    for f in conflicted:
        p = ws / f
        conflicted_text[f] = p.read_bytes().decode(errors="replace") if p.is_file() else None  # with its line endings
    staged: dict[str, str | None] = {}
    for f in gitops.git("diff", "--cached", "--name-only", "HEAD", cwd=ws, check=False).splitlines():
        if f and f not in conflicted_text:
            sha = gitops.git("rev-parse", "-q", "--verify", f":0:{f}", cwd=ws, check=False)
            staged[f] = sha or None
    return {"base": gitops.git("rev-parse", "HEAD", cwd=ws), "conflicted": conflicted_text, "staged": staged}


def _outside_matches(before: str, after: str) -> bool:
    """True if `after` keeps every line of `before` outside its conflict regions, in order, unchanged."""
    lines = before.splitlines(keepends=True)
    regions = _conflict_regions([ln.rstrip("\n") for ln in lines])
    pieces, pos = [], 0
    for first, last in regions:
        pieces.append("".join(lines[pos:first]))
        pos = last + 1
    pieces.append("".join(lines[pos:]))
    pattern = "(?s)^" + ".*?".join(re.escape(p) for p in pieces) + "$"
    return re.match(pattern, after) is not None


def _blob(ws: Path, rev: str, path: str) -> str | None:
    return gitops.git("rev-parse", "-q", "--verify", f"{rev}:{path}", cwd=ws, check=False) or None


def extra_changes(ws: Path, pre: dict, rev: str = "HEAD") -> list[str]:
    """Files where the resolution at `rev` touched lines outside the conflict hunks (or other files)."""
    base = pre["base"]
    extra = []
    changed = set(gitops.git("diff", "--name-only", base, rev, cwd=ws, check=False).splitlines()) - {""}
    for f in sorted(changed | set(pre["staged"]) | set(pre["conflicted"])):
        if f in pre["conflicted"]:
            before = pre["conflicted"][f]
            if before is None or not _conflict_regions(before.splitlines()):
                continue  # delete/modify or binary: any decision is "in the hunk"
            # `--filters`: as a checkout writes it, because `before` is the file of the checkout
            proc = subprocess.run(["git", "cat-file", "--filters", f"{rev}:{f}"], cwd=ws, capture_output=True)
            after = proc.stdout.decode(errors="replace") if proc.returncode == 0 else ""
            if proc.returncode != 0 or not _outside_matches(before, after):
                extra.append(f)
        elif _blob(ws, rev, f) != (pre["staged"][f] if f in pre["staged"] else _blob(ws, base, f)):
            extra.append(f)
    return extra


# ---- ping-pong between tickets: pure helpers over a JSON-able dict {"A|B": {"n": int, "files": [...]}}
PINGPONG_AT = 2


def pair_key(a: str, b: str) -> str:
    return "|".join(sorted((a, b)))


def record_pair(state: dict | None, a: str, b: str, files: list[str]) -> dict:
    """Count one more conflict between tickets a and b on `files`; returns a new state. a == b is ignored."""
    new = {k: {"n": int(v.get("n") or 0), "files": list(v.get("files") or [])} for k, v in (state or {}).items()}
    if a == b or not files:
        return new
    cur = new.setdefault(pair_key(a, b), {"n": 0, "files": []})
    if cur["n"] and not (set(cur["files"]) & set(files)):
        cur["n"], cur["files"] = 0, []  # a different set of files: not the same fight, start over
    cur["n"] += 1
    cur["files"] = sorted(set(cur["files"]) | set(files))
    return new


def pingpong(state: dict | None) -> list[tuple[str, str, list[str]]]:
    """Pairs that conflicted at least twice on overlapping files: (a, b, files)."""
    out = []
    for key, v in sorted((state or {}).items()):
        a, _, b = key.partition("|")
        if int(v.get("n") or 0) >= PINGPONG_AT and b:
            out.append((a, b, list(v.get("files") or [])))
    return out


def prune_pairs(state: dict | None, open_ids: set[str]) -> dict:
    """Drop pairs whose members are both done or gone (`open_ids` = ids of tickets not done)."""
    return {k: v for k, v in (state or {}).items() if set(k.split("|")) & open_ids}
