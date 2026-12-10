"""Releases: pick the next version, bump version files, roll the changelog. Pure functions, no git.

The git side (merge-back of hotfixes, fast-forward, tag, push) lives in `Engine.release`.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

SEMVER = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")
UNRELEASED = re.compile(r"^##[ \t]+unreleased[ \t]*$", re.I | re.M)
MINOR_WORDS = re.compile(r"^(add(s|ed)?|new|feat(ure)?s?|support(s|ed)?|introduc(e|es|ed))\b", re.I)


class ReleaseError(RuntimeError):
    pass


def parse_version(text: str | None) -> tuple[int, int, int] | None:
    m = SEMVER.match((text or "").strip())
    return (int(m[1]), int(m[2]), int(m[3])) if m else None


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
