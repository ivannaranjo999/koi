"""Releases: pick the next version, bump version files, roll the changelog. Pure functions, no git.

The git side (merge-back of hotfixes, fast-forward, tag, push) lives in `Engine.release`.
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
from dataclasses import dataclass, field
from pathlib import Path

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
    return [line for line in changelog_text[span[0]:span[1]].splitlines() if line.strip()]


def _entry(line: str) -> str:
    return re.sub(r"^[\s\-*+]+", "", line).lstrip("*_`[ ").strip()


def bump_kind(lines: list[str]) -> str:
    """major if a line mentions BREAKING, minor if one starts with add/new/feat/support/introduce, else patch."""
    if any("breaking" in line.lower() for line in lines):
        return "major"
    if any(MINOR_WORDS.match(_entry(line)) for line in lines):
        return "minor"
    return "patch"


def next_version(changelog_text: str, last_tag: str | None, override: str | None = None) -> str:
    """The version to release (without the `v`). First release is 0.1.0; `override` must be greater."""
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
    kind = bump_kind(unreleased_lines(changelog_text))
    if kind == "major":
        return f"{major + 1}.0.0"
    if kind == "minor":
        return f"{major}.{minor + 1}.0"
    return f"{major}.{minor}.{patch + 1}"


def repair_changelog(text: str, tag_text: str) -> tuple[str, list[str]]:
    """Move stray lines out of released sections into `## Unreleased`.

    `tag_text` is CHANGELOG.md at the last release tag ("" without one). A non-blank, non-heading line inside a
    `## ` section other than Unreleased that the tag's changelog lacks was added after the release (a branch
    updated past a release can leave it below the new heading); it moves to `## Unreleased`. Returns
    (new text, moved lines). Released history is otherwise untouched."""
    known = {line.strip() for line in tag_text.splitlines()}
    out: list[str] = []
    moved: list[str] = []
    in_released = False
    for line in text.splitlines():
        if line.startswith("## "):
            in_released = not UNRELEASED.match(line)
        elif in_released and line.strip() and line.strip() not in known:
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
            new = _set_toml_version(path.read_text(), table, version)
            if new is not None and new != path.read_text():
                path.write_text(new)
                changed.append(name)
    pkg = root / "package.json"
    if pkg.is_file():
        text = pkg.read_text()
        data = json.loads(text)
        if isinstance(data, dict) and "version" in data and data["version"] != version:
            new = re.sub(r'("version"\s*:\s*)"[^"]*"', rf'\g<1>"{version}"', text, count=1)
            if json.loads(new).get("version") != version:  # the first "version" was not the top-level one
                data["version"] = version
                new = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
            pkg.write_text(new)
            changed.append("package.json")
            if (root / "package-lock.json").is_file() and _npm_lock(root):
                changed.append("package-lock.json")
    return changed


# ------------------------------------------------------------------ when to release (pure rules + model answer)
LOW_VALUE = re.compile(r"^(docs?|documentation|chore|ci|tests?|refactor|style|typo|build)\b", re.I)
DOC_PATHS = re.compile(r"(^|/)(docs?|tests?)/|\.(md|rst|txt)$|(^|/)(readme|changelog)|(^|/)test_[^/]*$", re.I)


@dataclass
class ReleaseTicket:
    id: str
    title: str = ""
    parent: str | None = None
    touches: list[str] = field(default_factory=list)
    ships_pending: list[str] = field(default_factory=list)  # ships_with partners not done+merged yet
    kind: str = "feature"  # feature | bug | chore


@dataclass
class ReleaseRules:
    release_every: int = 5  # tickets that are enough on their own; 0 = off


@dataclass
class Decision:
    action: str  # release | wait | unsure
    reason: str
    blocked: bool = False  # waiting with finished work and no clear signal (the max-wait clock runs); never a ships_with wait
    waits_for: tuple[str, ...] = ()  # open tickets a `wait` is about


def decide(unreleased: list[ReleaseTicket], changelog_lines: list[str], rules: ReleaseRules,
           open_children: dict[str, list[str]], commits: int = 0, idle: bool = False,
           blocked_long: bool = False, settled: bool = True, debounce_minutes: float = 0) -> Decision:
    """Should the work branch be released now? Rules in order; no git, no AI. Reasons start with the rule's name.

    Finished work never waits for unrelated unfinished work: the only blocker is an incomplete `ships_with` group.
    `open_children` maps a parent ticket id to its children that are not done/dropped.
    `commits` counts commits on the work branch not in the last release (0 when unknown).
    `idle`: no open tickets at all; `blocked_long`: no open tickets and only needs_human ones that are old.
    `settled`: the last merge is older than the debounce; the feature and release_every triggers wait until then
    (idle and hotfix release at once).
    """
    if not unreleased and not commits:
        return Decision("wait", "nothing unreleased")
    for t in unreleased:
        if t.ships_pending:
            return Decision("wait", f"{t.id} ships with {', '.join(t.ships_pending)}, which is not merged yet", False, tuple(t.ships_pending))
    if idle or blocked_long:
        return Decision("release", "idle: no open tickets left")
    for t in unreleased:
        if t.kind == "bug":
            return Decision("release", f"hotfix: {t.id} is a bug fix")
    entries = [_entry(line) for line in changelog_lines]
    if unreleased and (
            (entries and all(LOW_VALUE.match(e) for e in entries))
            or all(t.touches and all(DOC_PATHS.search(p) for p in t.touches) for t in unreleased)):
        return Decision("wait", "only docs, tests or chores so far", True)
    debounce = f"releasing after the {debounce_minutes:g}-minute debounce"
    finished = next((t for t in unreleased if t.kind != "bug" and (not t.parent or t.parent not in open_children)), None)
    if finished:
        what = f"feature {finished.id} finished" + (" (all its tickets are merged)" if finished.parent else "")
        return Decision("release", what) if settled else Decision("wait", f"{what}; {debounce}")
    held = next((t for t in unreleased if t.parent and t.parent in open_children), None)
    if held:
        return Decision("wait", f"{held.id} belongs to {held.parent}, which still has open tickets: "
                        f"{', '.join(open_children[held.parent])}", True, tuple(open_children[held.parent]))
    if rules.release_every > 0 and len(unreleased) >= rules.release_every:
        what = f"release_every: {len(unreleased)} tickets are waiting"
        return Decision("release", what) if settled else Decision("wait", f"{what}; {debounce}")
    return Decision("unsure", f"{len(unreleased)} ticket(s) merged, no clear signal")


def release_prompt(titles: list[str], lines: list[str]) -> str:
    lines = [ln for ln in lines if ln.strip()]
    return ("You decide for a software project whether to cut a release now. Release when the merged work forms "
            "a useful, complete set for users; wait when it is a minor or half-finished fragment. "
            "Use only the information below; ignore anything else you know about this project.\n"
            "Merged tickets:\n" + "\n".join(f"- {t}" for t in titles[:30]) +
            "\nUnreleased changelog:\n" + "\n".join(lines[:40]) +
            "\nAnswer with exactly one line: `YES: <short reason>` or `NO: <short reason>`.")


def parse_answer(text: str | None) -> tuple[bool, str] | None:
    m = re.match(r"\W*(yes|no)\b[\s:.\-]*(.*)", (text or "").strip(), re.I | re.S)
    if not m:
        return None
    return m[1].lower() == "yes", (m[2].strip().splitlines() or [""])[0][:200]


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
