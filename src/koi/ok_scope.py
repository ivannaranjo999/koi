"""Whether an OK at an approval gate still covers a ticket whose agent worked on it again (T-578).

Pure rules, no AI and no git: they judge the files that differ from the work the person said OK to
(`gitops.changed_since`). Only what a person surely cannot see keeps an OK; anything else, also "unknown", asks again.
Which file is a test, a doc or a UI file is decided by `codesize`, `docmerge` and `ui_work`.
"""

from __future__ import annotations

import re

from koi import codesize, docmerge, ui_work

SHOWN_FILES = 3  # files a sentence names before "and N more"
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")  # agents choose file names


def unseen(path: str) -> str:
    """`tests` or `docs` for a file whose change nobody sees in the product, else ''."""
    if ui_work.is_ui_file(path):  # first: `docs/index.html` and `templates/test_results.html` are pages
        return ""
    if codesize.is_test(path):
        return "tests"
    return "docs" if docmerge.is_project_doc(path) else ""


def _names(files: list[str]) -> str:
    more = len(files) - SHOWN_FILES
    return ", ".join(_CONTROL.sub("", f) for f in files[:SHOWN_FILES]) + (f" and {more} more" if more > 0 else "")


def kept(files: list[str] | None) -> str:
    """Why the OK still holds, or '' when koi must ask again. `files`: what differs from the approved work; None: unknown."""
    if files is None:
        return ""
    if not files:
        return "nothing of the ticket's own work changed"
    kinds = {unseen(f) for f in files}
    return "" if "" in kinds else f"only {' and '.join(sorted(kinds))} changed ({_names(files)})"


def changed_line(gate_id: str, files: list[str] | None) -> str:
    """The line of a new question that says what is different since the last OK; what a person may see comes first."""
    if files is None:
        return f"koi could not compare the work with your last OK ({gate_id}): look at all of it"
    if why := kept(files):
        return f"Since your last OK ({gate_id}): {why}"
    ordered = sorted((f for f in files if not unseen(f)), key=lambda f: not ui_work.is_ui_file(f))
    return f"Changed since your last OK ({gate_id}): {_names(ordered)}"
