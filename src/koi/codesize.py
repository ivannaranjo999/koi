"""No-AI file size check: files a ticket grew past `code.max_file_lines`, and the `koi doctor` warning (git only).

Advisory only: nothing here blocks a ticket or changes its status."""
from __future__ import annotations

import fnmatch
import subprocess
from dataclasses import dataclass
from pathlib import Path

from koi import gitops

TEST_GLOBS = ("tests/**", "test/**", "**/test_*", "**/*_test.*", "**/*.test.*", "**/*.spec.*")
TEST_DIRS = {"tests", "test", "__tests__", "testdata"}


@dataclass
class Finding:
    path: str
    old: int
    new: int
    limit: int
    crossed: bool  # the file was within the limit before the ticket


def _match(path: str, patterns) -> bool:
    base = path.rsplit("/", 1)[-1]
    for p in patterns:
        if fnmatch.fnmatchcase(path, p) or (p.startswith("**/") and fnmatch.fnmatchcase(base, p[3:])):
            return True
    return False


def is_test(path: str) -> bool:
    """Whether a file belongs to the tests, by its folder or its name."""
    *folders, name = path.split("/")
    return bool(TEST_DIRS.intersection(folders)) or name == "conftest.py" or _match(path, TEST_GLOBS)


def limit_for(path: str, cfg_code) -> int:
    """The line limit of `path`: 0 when it is excluded or has no limit."""
    if _match(path, cfg_code.size_exclude):
        return 0
    if _match(path, TEST_GLOBS):
        return max(0, int(cfg_code.max_test_file_lines))
    return max(0, int(cfg_code.max_file_lines))


def count_lines(text: str | bytes | None) -> int:
    """Lines in `text`; a missing file or a binary blob (NUL byte) counts as 0."""
    if text is None:
        return 0
    if isinstance(text, bytes):
        if b"\0" in text:
            return 0
        text = text.decode("utf-8", "replace")
    elif "\0" in text:
        return 0
    return len(text.splitlines())


def vendored(repo: Path, paths: list[str]) -> set[str]:
    """Paths marked `linguist-vendored` or `linguist-generated` in .gitattributes (GitHub's convention for code
    that is not the project's own: bundled libraries, generated files). They have no size limit. Never raises."""
    if not paths:
        return set()
    try:
        p = subprocess.run(["git", "check-attr", "-z", "--stdin", "linguist-vendored", "linguist-generated"],
                           cwd=repo, input="\0".join(paths).encode(), capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return set()
    if p.returncode != 0:
        return set()
    parts = p.stdout.decode(errors="replace").split("\0")
    return {parts[i] for i in range(0, len(parts) - 2, 3) if parts[i + 2] in ("set", "true")}


def _show(repo: Path, rev: str, path: str) -> bytes | None:
    # Plain subprocess, not gitops.git: a path missing at `rev` (new file) must give None, not raise.
    p = subprocess.run(["git", "show", f"{rev}:{path}"], cwd=repo, capture_output=True)
    return p.stdout if p.returncode == 0 else None


def growth(repo: Path, base: str, head: str, cfg_code) -> list[Finding]:
    """Added or modified files of `base...head` that are now over their limit and grew."""
    if int(cfg_code.max_file_lines) <= 0:
        return []
    out = gitops.git("diff", "--name-only", "--no-renames", "--diff-filter=AM", f"{base}...{head}", cwd=repo)
    found: list[Finding] = []
    paths = out.splitlines()
    skip = vendored(repo, paths)
    for path in paths:
        limit = 0 if path in skip else limit_for(path, cfg_code)
        if not limit:
            continue
        new = count_lines(_show(repo, head, path))
        if new <= limit:
            continue
        old = count_lines(_show(repo, f"{base}", path))
        if new > old:
            found.append(Finding(path, old, new, limit, old <= limit))
    return found


def note(findings: list[Finding], hotfix: bool = False, tid: str = "") -> str:
    lines = [f"# {tid or 'ticket'} · coordinator", "## File size check",
             "Files this ticket grew past the size limit (advisory, never blocks):"]
    for f in findings:
        how = "crossed" if f.crossed else "grew while over"
        lines.append(f"- {f.path}: {f.old} → {f.new} lines, limit {f.limit}, {how}")
    if hotfix:
        lines.append("hotfix: informational only, do not request changes for size")
    return "\n".join(lines) + "\n"


def over_limit(repo: Path, cfg_code) -> list[tuple[str, int, int]]:
    """Tracked files (working tree) over their limit, largest first."""
    if int(cfg_code.max_file_lines) <= 0:
        return []
    res = []
    paths = gitops.git("ls-files", cwd=repo).splitlines()
    skip = vendored(repo, paths)
    for path in paths:
        limit = 0 if path in skip else limit_for(path, cfg_code)
        if not limit:
            continue
        try:
            n = count_lines((Path(repo) / path).read_bytes())
        except OSError:
            continue
        if n > limit:
            res.append((path, n, limit))
    return sorted(res, key=lambda r: -r[1])


def doctor_check(cfg):
    """One non-required warning listing files over the limit; [] when none or on any error."""
    from koi.doctor import Check
    try:
        files = over_limit(cfg.repo, cfg.code)
        if not files:
            return []
        top = ", ".join(f"{p} ({n})" for p, n, _ in files[:5])
        return [Check("code size", False, f"{len(files)} files over the limit: {top}"
                      + (", ..." if len(files) > 5 else ""),
                      "split them into focused modules; limits: code.max_file_lines", required=False)]
    except Exception:  # noqa: BLE001
        return []
