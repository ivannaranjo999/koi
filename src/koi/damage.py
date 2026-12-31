"""What a ticket's diff broke or removed besides doing its job (git only, no AI): lines changed outside the files the
plan named, deleted files and deleted tests. `damage_report.py` adds reverts and later bugs and sums it per model."""
from __future__ import annotations

import fnmatch
import re
import subprocess
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from koi import codesize, gitcore

# Changing these is a side effect of normal work, never "unrelated code" (deleting a document still counts).
SIDE_FILES = ("*.lock", "package-lock.json", "pnpm-lock.yaml", "go.sum", "*.min.*", "*.snap")
SIDE_DIRS = ("node_modules/", "dist/", "build/", "vendor/")
MIN_REASON, MAX_REASON = 10, 300

_TESTS = (re.compile(r"^\s*(?:async\s+)?def (test\w*)"),  # Python
          re.compile(r"""^\s*(?:it|test)(?:\.\w+)*\(\s*(["'`].+?["'`])"""),  # JavaScript, TypeScript
          re.compile(r"^func (Test\w+)\("),  # Go
          re.compile(r"^\s*(#\[(?:\w+::)?test\]|@Test\b)"))  # Rust, Java, Kotlin: no name on the line, only counted


@dataclass
class FileDamage:
    path: str
    added: int
    removed: int
    deleted: bool = False
    outside: bool = False  # no plan covers this file (see `measure`)
    tests: list[str] = field(default_factory=list)  # tests that are gone from the whole diff


@dataclass
class Damage:
    planned: bool  # a plan named files; without one the outside lines are not counted (n/a)
    files: list[FileDamage]

    @property
    def outside(self) -> list[FileDamage]:
        return [f for f in self.files if f.outside]

    @property
    def outside_lines(self) -> int:
        return sum(f.added + f.removed for f in self.outside) if self.planned else 0

    @property
    def outside_removed(self) -> int:
        return sum(f.removed for f in self.outside)

    @property
    def deleted_tests(self) -> int:
        return sum(len(f.tests) for f in self.files)

    def unrelated(self, limit: int, accepted=()) -> list[FileDamage]:
        """The outside files whose code was deleted or rewritten, [] when that stays small: no deleted file or test
        and fewer than `limit` removed lines in all. `accepted`: paths a run already gave a reason for."""
        left = [f for f in self.outside if f.path not in accepted and (f.removed or f.deleted)]
        big = sum(f.removed for f in left) >= max(1, limit) or any(f.deleted or f.tests for f in left)
        return left if big else []


def reason(result: dict) -> str:
    """`removal_reason` of result.json as one line; "" when missing or too short to say anything."""
    v = (result or {}).get("removal_reason")
    text = " ".join(v.split())[:MAX_REASON] if isinstance(v, str) else ""
    return text if len(text) >= MIN_REASON else ""


def named(path: str, plan: list[str]) -> bool:
    """Did the plan name `path`: the file, a glob, a folder above it, or the code file this test file is for?"""
    stem = re.sub(r"^test_|(_test|\.test|\.spec)$", "", Path(path).stem) if codesize._match(path, codesize.TEST_GLOBS) else ""
    for raw in plan:
        p = raw.split(" (", 1)[0].strip().removeprefix("./")
        if not p:
            continue
        if path == p or fnmatch.fnmatchcase(path, p) or path.startswith(p.rstrip("/") + "/"):
            return True
        if p.startswith("**/") and fnmatch.fnmatchcase(path, p[3:]):
            return True
        if stem and stem == Path(p).stem:
            return True
    return False


def generated(path: str) -> bool:
    """A file tools write: a lock file, a build output, a bundled library."""
    base = path.rsplit("/", 1)[-1]
    return any(fnmatch.fnmatchcase(base, p) for p in SIDE_FILES) or any(f"/{d}" in f"/{path}" for d in SIDE_DIRS)


def _side(path: str, deleted: bool) -> bool:
    return generated(path) or (path.lower().endswith(".md") and not deleted)


def _diff(repo: Path, span: str, *args: str) -> str:
    # Not gitops.git: a diff may hold bytes that are not UTF-8, and -z output must not be stripped.
    p = subprocess.run(["git", "-c", "core.quotepath=off", "diff", "-M", "--no-color", "--no-ext-diff", "--no-textconv",
                        *args, span, "--"], cwd=repo, capture_output=True)
    if p.returncode != 0:
        raise gitcore.GitError(f"git diff {span}: {p.stderr.decode(errors='replace').strip()}")
    return p.stdout.decode(errors="replace")


def numstat(repo: Path, span: str, *args: str) -> list[tuple[str, str, int, int]]:
    """(old path, new path, added, removed) of each file `span` changed; binary files count 0 lines. `args`: more
    options of `git diff`."""
    parts, out, i = _diff(repo, span, "--numstat", "-z", *args).split("\0"), [], 0
    while i < len(parts) and parts[i]:
        added, removed, path = parts[i].split("\t", 2)
        old = path
        if not path:  # a rename: the two paths follow
            old, path = parts[i + 1], parts[i + 2]
            i += 2
        out.append((old, path, int(added) if added.isdigit() else 0, int(removed) if removed.isdigit() else 0))
        i += 1
    return out


def _lost_tests(patch: str) -> dict[str, list[str]]:
    """Test names removed from test files and not added anywhere in the patch (a moved test is not lost)."""
    removed: list[tuple[str, str]] = []
    added: Counter = Counter()
    path, is_test = "", False
    for line in patch.splitlines():
        if line.startswith("diff --git "):
            path = line.rsplit(" b/", 1)[-1]
            is_test = codesize._match(path, codesize.TEST_GLOBS)
        elif is_test and line[:1] in "+-":
            m = next((m for m in (rx.match(line[1:]) for rx in _TESTS) if m), None)
            if m and line[0] == "+":
                added[m.group(1)] += 1
            elif m:
                removed.append((path, m.group(1)))
    out: dict[str, list[str]] = {}
    for where, name in removed:
        if added[name] > 0:
            added[name] -= 1
        else:
            out.setdefault(where, []).append(name)
    return out


def measure(repo: Path, base: str, head: str, plan: list[str], own: list[str] | None = None) -> Damage:
    """The damage of `base...head` against the files the plan named. Raises GitError when git cannot tell.
    `own`: without a plan, the files a builder listed after its run. They cover its edits, never a deleted file."""
    scope = plan or own or []
    self_planned = not plan and own is not None
    span = f"{base}...{head}"
    stats = numstat(repo, span)
    gone = {p for p in _diff(repo, span, "--name-only", "--diff-filter=D", "-z").split("\0") if p}
    lost = _lost_tests(_diff(repo, span, "-U0"))
    generated = codesize.vendored(repo, [new for _, new, _, _ in stats])
    files = []
    for old, new, added, removed in stats:
        deleted = new in gone
        uncovered = bool(scope) and not named(new, scope) and not named(old, scope)
        outside = (uncovered or (self_planned and deleted)) and new not in generated and not _side(new, deleted)
        files.append(FileDamage(new, added, removed, deleted, outside, lost.get(new, [])))
    return Damage(bool(plan), files)


def note(tid: str, found: list[FileDamage]) -> str:
    """The handoff for a coding run whose diff goes back before review."""
    lines = [f"# {tid} · coordinator", "## Unrelated code was deleted or rewritten: the ticket did not go to review",
             "No plan made before the build named these files (a list written after it does not count for deleted files), "
             "and this branch removes code from them:"]
    for f in found[:20]:
        what = "file deleted" if f.deleted else f"{f.removed} lines removed, {f.added} added"
        tests = f"; tests gone: {', '.join(f.tests[:5])}" + (", ..." if len(f.tests) > 5 else "") if f.tests else ""
        lines.append(f"- {f.path}: {what}{tests}")
    if len(found) > 20:
        lines.append(f"- and {len(found) - 20} more")
    lines += ["## Next step", "Restore what the ticket does not need "
              "(`git checkout $(git merge-base origin/main HEAD) -- <file>`) and commit. "
              'If the ticket needs the removal, keep it and set "removal_reason": "<why>" in result.json.']
    return "\n".join(lines) + "\n"
