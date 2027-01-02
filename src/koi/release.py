"""Releases: pick the next version, bump version files, roll the changelog. No git.

The git side (merge-back of hotfixes, fast-forward, tag, push) lives in `Engine.release`; when to release is
decided in `release_decide.py`. `ask_model` is the one model call.
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import re
import socket
import uuid
import shutil
import subprocess
from pathlib import Path

from koi import textfile
from koi.release_decide import _entry

SEMVER = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")
UNRELEASED = re.compile(r"^##[ \t]+unreleased[ \t]*$", re.I | re.M)
MINOR_WORDS = re.compile(r"^(add(s|ed)?|new|feat(ure)?s?|support(s|ed)?|introduc(e|es|ed))\b", re.I)


class ReleaseError(RuntimeError):
    pass


class ReleaseBusy(ReleaseError):
    """Another release holds the lock."""


class ReleaseLock:
    """One release at a time per project: a lock file created atomically (works across processes).

    Stale when the holder's pid is dead (same host), when it is older than `max_age_s`, or when it is
    unreadable and over a minute old. A busy lock raises `ReleaseBusy`; nobody waits.
    """

    def __init__(self, path: Path, by: str, max_age_s: float) -> None:
        self.path, self.by, self.max_age_s = Path(path), by, max_age_s
        self.token = uuid.uuid4().hex
        self.stale_reason: str | None = None
        self._held = False

    def _stale(self) -> str | None:
        try:
            raw = self.path.read_text()
            mtime = self.path.stat().st_mtime
        except OSError:
            return "gone"  # vanished: just retry
        try:
            info = json.loads(raw)
            pid, started = int(info["pid"]), _dt.datetime.fromisoformat(info["started"])
        except (ValueError, KeyError, TypeError):
            import time
            return "unreadable lock file" if time.time() - mtime > 60 else None
        age = (_dt.datetime.now(_dt.timezone.utc) - started).total_seconds()
        if age > self.max_age_s:
            return f"lock from pid {pid} ({info.get('by')}) is {int(age // 60)} min old"
        if info.get("host") == socket.gethostname() and pid != os.getpid():
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return f"pid {pid} ({info.get('by')}) is gone"
            except PermissionError:
                pass
        return None

    def busy(self) -> bool:
        """Is a release running (in any process)? Only looks, never takes or removes the lock."""
        return self.path.exists() and self._stale() is None

    def _busy(self) -> ReleaseBusy:
        try:
            i = json.loads(self.path.read_text())
            return ReleaseBusy(f"a release is already running (started {i.get('started')} by {i.get('by')}, "
                               f"pid {i.get('pid')}); try again when it has finished")
        except (OSError, ValueError, AttributeError):
            return ReleaseBusy("a release is already running; try again when it has finished")

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = json.dumps({"pid": os.getpid(), "host": socket.gethostname(), "by": self.by, "token": self.token,
                           "started": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")})
        for _ in range(3):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
            except FileExistsError:
                reason = self._stale()
                if reason is None:
                    raise self._busy() from None
                if reason != "gone":
                    self.stale_reason = reason
                    try:
                        self.path.unlink()
                    except FileNotFoundError:
                        pass
                continue
            with os.fdopen(fd, "w") as f:
                f.write(data)
            self._held = True
            return
        raise self._busy()

    def release(self) -> None:
        if not self._held:
            return
        self._held = False
        try:
            if json.loads(self.path.read_text()).get("token") == self.token:  # never delete someone else's lock
                self.path.unlink()
        except (OSError, ValueError, AttributeError):
            pass

    def __enter__(self) -> "ReleaseLock":
        self.acquire()
        return self

    def __exit__(self, *exc) -> None:
        self.release()


def parse_version(text: str | None) -> tuple[int, int, int] | None:
    m = SEMVER.match((text or "").strip())
    return (int(m[1]), int(m[2]), int(m[3])) if m else None


def next_patch(tag: str) -> str:
    """The next patch tag: v1.4.2 -> v1.4.3, v1.4 -> v1.4.1, 1.4.2 -> 1.4.3 (the `v` prefix is kept as given)."""
    m = re.match(r"^\s*(v?)(\d+)(?:\.(\d+))?(?:\.(\d+))?\s*$", tag or "")
    if not m:
        raise ReleaseError(f"not a version: {tag!r}")
    return f"{m[1]}{int(m[2])}.{int(m[3] or 0)}.{int(m[4] or 0) + 1}"


def latest_tag(tags: list[str]) -> str | None:
    """The highest `vX.Y.Z` tag in the list (other tags are ignored)."""
    versions = [(parse_version(t), t) for t in tags if t.startswith("v") and parse_version(t)]
    return max(versions)[1] if versions else None


def _section(text: str) -> tuple[int, int] | None:
    """(start, end) of the body under `## Unreleased`, or None without that heading."""
    m = UNRELEASED.search(text)
    if not m:
        return None
    nxt = re.compile(r"^##\s", re.M).search(text, m.end())
    return m.end(), nxt.start() if nxt else len(text)


def unreleased_lines(changelog_text: str) -> list[str]:
    """The non-empty lines under `## Unreleased` (until the next `## ` heading)."""
    span = _section(changelog_text)
    if not span:
        return []
    return [line.rstrip("\n") for line in textfile.lines(changelog_text[span[0]:span[1]]) if line.strip()]


def bump_kind(lines: list[str]) -> str:
    """major if a line mentions BREAKING, minor if one starts with add/new/feat/support/introduce, else patch."""
    if any("breaking" in line.lower() for line in lines):
        return "major"
    if any(MINOR_WORDS.match(_entry(line)) for line in lines):
        return "minor"
    return "patch"


def linux_kind(kinds: list[str]) -> str:
    """`git.version_scheme: linux`: a feature raises the second number, all else the third; never the first."""
    return "minor" if "feature" in kinds else "patch"


def next_version(changelog_text: str, last_tag: str | None, override: str | None = None,
                 kinds: list[str] | None = None) -> str:
    """The version to release (without the `v`). First release is 0.1.0; `override` must be greater.
    With `kinds` (the ticket kinds of the release, linux scheme) they decide, else the changelog words."""
    last = parse_version(last_tag)
    if override:
        wanted = parse_version(override)
        if not wanted:
            raise ReleaseError(f"{override!r} is not a version like 1.2.3")
        if last and wanted <= last:
            raise ReleaseError(f"version {override} is not greater than the last release {last_tag}")
        return "%d.%d.%d" % wanted
    if not last:
        return "0.1.0"
    major, minor, patch = last
    kind = bump_kind(unreleased_lines(changelog_text)) if kinds is None else linux_kind(kinds)
    if kind == "major":
        return f"{major + 1}.0.0"
    if kind == "minor":
        return f"{major}.{minor + 1}.0"
    return f"{major}.{minor}.{patch + 1}"


def _released(text: str) -> dict[str, set[str]]:
    """The non-blank lines (stripped) under each `## ` heading other than Unreleased."""
    sections: dict[str, set[str]] = {}
    current: set[str] | None = None
    for line in textfile.lines(text):
        if line.startswith("## "):
            current = None if UNRELEASED.match(line) else sections.setdefault(line.strip(), set())
        elif current is not None and line.strip():
            current.add(line.strip())
    return sections


def _late_addition_headings(text: str, tag_text: str) -> set[str]:
    """The released headings of `text` that may hold late lines: their sections were not rewritten.

    A section must still have every line it had at the tag. A heading the tag lacks counts only while every
    released heading of the tag is still there; otherwise versions were regrouped or renamed."""
    before, now = _released(tag_text), _released(text)
    same_headings = before.keys() <= now.keys()
    return {heading for heading, lines in now.items()
            if (before[heading] <= lines if heading in before else same_headings)}


def repair_changelog(text: str, tag_text: str) -> tuple[str, list[str]]:
    """Move stray lines out of released sections into `## Unreleased`.

    `tag_text` is CHANGELOG.md at the last release tag ("" without one). A non-blank line inside a released
    `## ` section that the tag's changelog lacks was added after the release (a branch updated past a release
    can leave it below the new heading); it moves to `## Unreleased`. That holds only for a pure addition: a
    section with an edited or removed line was rewritten on purpose and stays as it is. Returns (new text,
    moved lines). Released history is otherwise untouched."""
    known = {line.strip() for line in textfile.lines(tag_text)}
    late = _late_addition_headings(text, tag_text)
    out: list[str] = []
    moved: list[str] = []
    movable = False
    for line in textfile.lines(text):
        line = line.rstrip("\n")
        if line.startswith("## "):
            movable = line.strip() in late
        elif movable and line.strip() and line.strip() not in known:
            moved.append(line)
            continue
        out.append(line)
    if not moved:
        return text, []
    new = "\n".join(out) + ("\n" if text.endswith("\n") else "")
    return add_unreleased(new, moved), moved


def add_unreleased(text: str, lines: list[str]) -> str:
    """Append `lines` to the end of the `## Unreleased` section (the heading is created before the first
    `## ` heading when missing)."""
    span = _section(text)
    if not span:
        first = re.search(r"^##\s", text, re.M)
        at = first.start() if first else len(text)
        head = text[:at].rstrip("\n")
        return (head + "\n\n" if head else "") + "## Unreleased\n\n" + "\n".join(lines) + "\n\n" + text[at:] \
            if first else (head + "\n\n" if head else "") + "## Unreleased\n\n" + "\n".join(lines) + "\n"
    start, end = span
    body = text[start:end].rstrip("\n")
    return text[:start] + body + "\n" + "\n".join(lines) + "\n" + ("\n" if end < len(text) else "") + text[end:]


def roll_changelog(text: str, version: str, date: str) -> str:
    """`## Unreleased` becomes `## vX.Y.Z (date)` under a fresh, empty `## Unreleased`."""
    if not unreleased_lines(text):
        raise ReleaseError("nothing to release: CHANGELOG.md has no entries under ## Unreleased")
    m = UNRELEASED.search(text)
    return text[:m.start()] + f"## Unreleased\n\n## v{version} ({date})" + text[m.end():]


def section_text(text: str, version: str) -> str:
    """The body of `## vX.Y.Z (...)` (the release notes), stripped; empty when the section is missing."""
    m = re.search(rf"^##[ \t]+v{re.escape(version)}\b.*$", text, re.M)
    if not m:
        return ""
    nxt = re.compile(r"^##\s", re.M).search(text, m.end())
    return text[m.end():nxt.start() if nxt else len(text)].strip()


def partial_notes(included: list[tuple[str, str | None]], children: dict[str, tuple[int, int]]) -> list[str]:
    """Lines for released tickets whose parent idea is not finished: `part N of M of T-x`.

    `included` is (ticket id, parent id or None); `children` maps a parent to (done, total) over its
    non-dropped children. Complete parents, standalone tickets and unknown parents add nothing."""
    out = []
    for tid, parent in included:
        if not parent or parent not in children:
            continue
        done, total = children[parent]
        if done < total:
            out.append(f"- {tid}: part {done} of {total} of {parent} (more follows in a later release)")
    return out


def _set_toml_version(text: str, table: str, version: str) -> str | None:
    """Replace `version = "..."` inside [table]; None if there is none."""
    head = re.search(rf"^\[{re.escape(table)}\]\s*$", text, re.M)
    if not head:
        return None
    nxt = re.compile(r"^\[", re.M).search(text, head.end())
    end = nxt.start() if nxt else len(text)
    body = text[head.end():end]
    new_body, n = re.subn(r'^(version\s*=\s*)(["\'])[^"\']*\2', rf"\g<1>\g<2>{version}\g<2>", body, count=1,
                          flags=re.M)
    return text[:head.end()] + new_body + text[end:] if n else None


def _npm_lock(root: Path) -> bool:
    """Refresh package-lock.json after a package.json bump. False when npm is not installed."""
    npm = shutil.which("npm")
    if not npm:
        return False
    proc = subprocess.run([npm, "install", "--package-lock-only", "--ignore-scripts", "--no-audit", "--no-fund"],
                          cwd=root, capture_output=True, text=True, timeout=600)
    if proc.returncode != 0:
        raise ReleaseError(f"npm install --package-lock-only failed: {(proc.stderr or proc.stdout).strip()[-500:]}")
    return True


def bump_files(root: Path, version: str) -> list[str]:
    """Set the version in pyproject.toml ([project]), package.json (+ lock via npm) and Cargo.toml ([package]).

    Missing files (or files without a version) are skipped. Returns the changed file names.
    """
    changed = []
    for name, table in (("pyproject.toml", "project"), ("Cargo.toml", "package")):
        path = root / name
        if path.is_file():
            text = textfile.read(path)
            new = _set_toml_version(text, table, version)
            if new is not None and new != text:
                textfile.write_like(path, new)
                changed.append(name)
    pkg = root / "package.json"
    if pkg.is_file():
        text = textfile.read(pkg)
        data = json.loads(text)
        if isinstance(data, dict) and "version" in data and data["version"] != version:
            new = re.sub(r'("version"\s*:\s*)"[^"]*"', rf'\g<1>"{version}"', text, count=1)
            if json.loads(new).get("version") != version:  # the first "version" was not the top-level one
                data["version"] = version
                new = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
            textfile.write_like(pkg, new)
            changed.append("package.json")
            if (root / "package-lock.json").is_file() and _npm_lock(root):
                changed.append("package-lock.json")
    return changed


def ask_model(prompt: str, model: str, timeout: int = 90, claude_bin: str = "claude") -> str:
    """One short headless `claude -p` call with the small model; returns its text. Raises on any failure."""
    import os
    import tempfile

    from koi.usage import usage_env

    with tempfile.TemporaryDirectory(prefix="koi-release-") as tmp:
        proc = subprocess.run(
            [claude_bin, "-p", prompt, "--model", model, "--output-format", "json", "--no-session-persistence",
             "--max-turns", "1", "--effort", "low"],
            capture_output=True, text=True, timeout=timeout, cwd=tmp, env=usage_env(dict(os.environ)))
    data = json.loads(proc.stdout)
    if data.get("is_error"):
        raise ReleaseError("model call failed")
    return str(data.get("result", ""))
