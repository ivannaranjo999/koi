"""The prompt section of an existing project (`code.small_changes`): what it keeps, and to change no more than asked.

The facts are read from git at each run, so nothing is stored and nothing can go stale. Whether a file is a test or a
doc comes from `codesize.is_test` and `docmerge.is_project_doc`."""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from koi import codesize, docmerge, gitcore, project_image, project_kind

TITLE = "## Existing project: small changes only"
_CHANGELOG = re.compile(r"(changelog|changes|history|news)([-_.].*)?", re.IGNORECASE)
_PROSE = ("", ".md", ".markdown", ".rst", ".adoc", ".txt", ".org")  # history.py is code, not a changelog
_FRAGMENTS = ("changelog.d", "changes.d", "newsfragments", ".changeset")  # one file per change
_SHOWN = 4  # names listed per fact


@dataclass(frozen=True)
class Facts:
    changelog: tuple[str, ...] = ()
    tests: tuple[str, ...] = ()
    docs: tuple[str, ...] = ()


def _changelogs(files: list[str]) -> list[str]:
    """The top folder's, else the one of `docs/`, else those of the parts of the project."""
    found = [f for f in files if _CHANGELOG.fullmatch(PurePosixPath(f).name)
             and PurePosixPath(f).suffix.lower() in _PROSE]
    for where in (("",), ("docs", "doc", "debian")):
        here = [f for f in found if f.rpartition("/")[0].lower() in where]
        if here:
            return here
    named = [f for f in found if PurePosixPath(f).name.lower().startswith("changelog")]
    fragments = sorted({f"{f.split('/')[0]}/" for f in files if "/" in f and f.split("/")[0].lower() in _FRAGMENTS})
    return fragments or named


def _test_places(files: list[str]) -> list[str]:
    """The test folders, each once; test files that lie beside the code are named themselves."""
    folders, beside = [], []
    for f in files:
        if not codesize.is_test(f):
            continue
        parts = f.split("/")
        at = next((i for i, p in enumerate(parts[:-1]) if codesize.is_test("/".join(parts[:i + 1]) + "/x")), None)
        if at is None:
            beside.append(f)
        else:
            folders.append("/".join(parts[:at + 1]) + "/")
    return [*dict.fromkeys(folders), *beside]


def _docs(files: list[str], changelog: list[str]) -> list[str]:
    """The docs folder and the READMEs: where a project describes what it does."""
    found = [f for f in files if f not in changelog and docmerge.is_project_doc(f)]
    folders = [f"{f.split('/')[0]}/" for f in found if "/" in f and f.split("/")[0].lower() in ("docs", "doc")]
    readmes = sorted((f for f in found if PurePosixPath(f).name.lower().startswith("readme")),
                     key=lambda f: (f.count("/"), f))
    top = [f for f in readmes if "/" not in f]
    return [*dict.fromkeys(folders), *(top or readmes)]


def facts(repo: Path, rev: str | None = None) -> Facts:
    """What the project has at `rev` (the base of a run, so what the ticket itself added does not count), or in the
    index when `rev` is None."""
    args = ("ls-files", "-z") if rev is None else ("ls-tree", "-r", "-z", "--name-only", rev)
    files = [f for f in gitcore.git(*args, cwd=repo).split("\0") if f and f.isprintable() and "`" not in f]
    changelog = _changelogs(files)
    return Facts(tuple(changelog), tuple(_test_places(files)), tuple(_docs(files, changelog)))


def _names(names: tuple[str, ...]) -> str:
    more = f" and {len(names) - _SHOWN} more" if len(names) > _SHOWN else ""
    return ", ".join(f"`{n}`" for n in names[:_SHOWN]) + more


def prompt_block(found: Facts | None, role: str, old: str = "", versions: str = "") -> str:
    """The section for the user prompt of `role`. `found` is None when koi could not read the project's files; `old`: the
    line about tests that already fail (`old_failures.prompt_line`); `versions`: the one about the language versions of
    the project's own image (`project_image.prompt_line`)."""
    lines = [TITLE, "",
             "This project already has a history and its own ways. Follow them.",
             "- Make the smallest change that solves the ticket. No reformatting, renaming, upgrades or refactoring on "
             "the way, and no splitting of long files to meet a size limit.",
             "- Keep each file's line endings, encoding and indentation. Use the same language level and the libraries "
             "the project already uses.",
             *([versions] if versions else [])]
    if role == "resolver":
        return "\n".join(lines) + "\n"
    changelog = tests = docs = None
    if found is not None:
        changelog = (f"the project keeps {_names(found.changelog)}: add to it in its own format." if found.changelog
                     else "koi found none: add no line and do not create one.")
        tests = (f"the project has them in {_names(found.tests)}: add a small one there." if found.tests
                 else "koi found none: set up none; save the output before and after the change in `out/proof/`.")
        docs = (f"the project has {_names(found.docs)}: change them only where they already describe this behaviour."
                if found.docs else "koi found no README or docs folder: write none.")
    lines += [
        "- Changelog: " + (changelog or "a line only if the project keeps one, in its own format; create none."),
        "- Tests: " + (tests or "a small one where the project has a place for it; otherwise save the output before "
                       "and after the change in `out/proof/`."),
        "- Docs: " + (docs or "only where the project already documents this behaviour."),
        *([old] if old else []),
        "- What you notice beside the ticket goes into `handoff.md`, not into the diff."]
    if role == "reviewer":
        lines.append("- As the reviewer: ask for nothing this section rules out. A change larger than the ticket needs "
                     "is a reason to request changes.")
    return "\n".join(lines) + "\n"


def for_run(cfg: Any, repo: Path, role: str, rev: str | None, record: Callable[[str, str], None],
            old: str = "") -> str:
    """The section of one run, "" for a normal project. Never stops a run."""
    if not project_kind.small(cfg):
        return ""
    try:
        found = facts(repo, rev)
    except (OSError, gitcore.GitError) as e:
        record("stage_context_error", f"could not read the project's files: {e}")
        found = None
    return prompt_block(found, role, old, project_image.prompt_line(cfg))
