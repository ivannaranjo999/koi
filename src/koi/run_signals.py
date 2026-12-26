"""What a run did so far, as facts: files changed, test results over time, turns and context used (pure, no AI, no git).

Reads the `koi.feed.Feed` of a run and builds every text about these facts; the dashboard only draws them. What the
agent's tool does not report is None or left out, never 0.
"""

from __future__ import annotations

from koi import textfmt
from koi.feed import Feed
from koi.feed_words import Action, project_path

PREVIEW = 12  # diff lines shown of a file
TESTS = 8  # test results kept
UNNAMED = "a file"  # what koi.feed_words calls a file the tool did not name


def _size(added: int | None, removed: int | None) -> str:
    return "" if added is None or removed is None else f"+{added} -{removed}"


def _total(counts: list[int | None]) -> int | None:
    """The sum; None when a part of it is unknown, because a smaller number would be wrong."""
    return None if None in counts else sum(c or 0 for c in counts)


def _files(actions: list[Action]) -> list[dict]:
    """One row per file the edit tools changed, newest change first."""
    edits: dict[str, list[Action]] = {}
    for a in actions:
        if a.kind != "edit" or a.shell or a.error or not a.done:
            continue
        for path in dict.fromkeys(project_path(t) for t in a.targets if t != UNNAMED):
            if path:
                edits[path] = edits.pop(path, []) + [a]  # to the end: the newest change
    rows = []
    for path, done in reversed(edits.items()):
        added, removed = _total([a.added for a in done]), _total([a.removed for a in done])
        rows.append({"path": path, "added": added, "removed": removed, "size": _size(added, removed),
                     "label": f"last changes of {path}",  # what a screen reader calls the preview
                     "preview": [line for a in done for line in a.diff][-PREVIEW:]})
    return rows


def _tests(actions: list[Action]) -> list[dict]:
    out: list[dict] = []
    for a in actions:
        if a.tested and (not out or (out[-1]["failed"], out[-1]["passed"]) != a.tested):
            out.append({"failed": a.tested[0], "passed": a.tested[1]})
    return out[-TESTS:]


def _tests_text(tests: list[dict]) -> str:
    """`failing 3 -> 1 -> 0`; `?` = failed without a number."""
    if not tests:
        return ""
    failed = [t["failed"] for t in tests]
    if not any(f != 0 for f in failed):
        passed = tests[-1]["passed"]
        return f"{passed} tests passed" if passed and passed > 1 else "tests passed"
    steps = [f for i, f in enumerate(failed) if not i or f != failed[i - 1]]
    if steps == [None]:
        return "tests failing"
    return "failing " + " -> ".join("?" if f is None else str(f) for f in steps)


def _files_text(files: list[dict]) -> str:
    if not files:
        return ""
    size = _size(_total([f["added"] for f in files]), _total([f["removed"] for f in files]))
    return f"{len(files)} {'file' if len(files) == 1 else 'files'} changed" + (f", {size}" if size else "")


def _turns_text(turns: int | None, cap: int | None) -> str:
    if not turns:
        return ""
    return f"{turns} of {cap} turns" if cap else f"{turns} {'turn' if turns == 1 else 'turns'}"


def signals(feed: Feed, max_turns: int | None = None) -> dict:
    """The facts of a run and, under `texts`, the words for them ("" = nothing to say)."""
    files, tests = _files(feed.actions), _tests(feed.actions)
    turns, context, cap = feed.turns or None, feed.context or None, max_turns or None
    return {"files": files, "tests": tests, "budget": {"turns": turns, "max_turns": cap, "context": context},
            "texts": {"files": _files_text(files), "tests": _tests_text(tests), "turns": _turns_text(turns, cap),
                      "context": f"{textfmt.human(context).replace('.0', '')} context" if context else ""}}
