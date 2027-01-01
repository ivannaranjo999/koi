"""What a run read from the brain notes and from the code, and the report of it (pure but for listing the run's
note folders; no AI).

Sizes are estimates (characters / 4) of the text the tools gave back; screenshots are not text and count nothing."""

from __future__ import annotations

import datetime as dt
import fnmatch
import json
import posixpath
from dataclasses import dataclass, field
from pathlib import Path

from koi import feed_shell
from koi.mcp_usage import estimate_tokens
from koi.runners.docker import ROOT
from koi.textfmt import human

BRAIN_FOLDERS = ("ctx/brain", "ctx/brain-staged")
DAYS = 7
TITLE = f"Read per run, estimated (characters / 4), last {DAYS} days and the {DAYS} before"
HEADERS = ["ROLE", "DAYS", "RUNS", "NOTE TOKENS", "CODE TOKENS", "NOTES"]
_WINDOWS = (("recent", f"last {DAYS}"), ("previous", f"{DAYS} before"))


@dataclass
class Read:
    brain_tokens: int = 0
    code_tokens: int = 0
    notes: list[str] = field(default_factory=list)


class _Places:
    """The folders of one run, as the agent saw them: in the container, or on the host with the local runner."""

    def __init__(self, workdir: Path):
        self.workdir = workdir
        self.roots = list(dict.fromkeys([ROOT, str(workdir), str(workdir.resolve())]))
        self.start = posixpath.join(ROOT if self._docker() else str(workdir), "repo")

    def _docker(self) -> bool:
        try:  # ctx/run.sh starts in the run's repo, so it says which folder names the agent used
            return f"cd {ROOT}/repo " in (self.workdir / "ctx" / "run.sh").read_text(errors="replace")
        except OSError:
            return True

    def kind(self, path: str) -> tuple[str, str]:
        """("brain", folder) | ("code", "") | ("", "") for an absolute path."""
        path = posixpath.normpath(path)
        for root in self.roots:
            for folder, kind in [(f, "brain") for f in BRAIN_FOLDERS] + [("repo", "code")]:
                top = posixpath.join(root, folder)
                if path == top or path.startswith(top + "/"):
                    return kind, folder if kind == "brain" else ""
        return "", ""

    def notes(self, path: str, folder: str) -> list[str]:
        """The notes a file argument names; a pattern is matched against the notes the run had."""
        name = posixpath.basename(posixpath.normpath(path))
        if "*" in name or "?" in name:
            have = sorted(p.name for p in (self.workdir / folder).glob("*.md"))
            return fnmatch.filter(have, name)
        return [name] if name.endswith(".md") else []


def _targets(name: str, args: dict, places: _Places, cwd: str) -> tuple[list[str | None], str]:
    """(what a tool call reads, one entry per file or other output; the folder the shell is in afterwards)."""
    if name == "Read":
        path = args.get("file_path")
        return ([posixpath.join(places.start, str(path))] if path else []), cwd
    if name == "Grep":
        return [posixpath.join(places.start, str(args.get("path") or ""))], cwd
    if name != "Bash":
        return [], cwd
    commands, _, cwd = feed_shell.parts(str(args.get("command") or ""), cwd)
    out: list[str | None] = []
    for c in commands:
        files = c.targets if c.kind == "read" else c.paths if c.kind == "search" else []
        out += files or [None]  # output of something else in the same command line
    return out, cwd


def _text(content) -> str:
    """The text of a tool result; image blocks have none."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    return "".join(str(b.get("text") or "") for b in content if isinstance(b, dict) and b.get("type") == "text")


def _blocks(line: str):
    try:
        ev = json.loads(line)
        content = ev["message"]["content"]
        return ev, [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []
    except (ValueError, KeyError, TypeError):
        return {}, []


def parse(path: Path, workdir: Path) -> Read | None:
    """What the agent and its helpers read, from a claude stream; None without a transcript."""
    if not path.is_file():
        return None
    places, got, seen = _Places(workdir), Read(), False
    folders: dict[object, str] = {}  # agent (None or a helper's call) -> its shell's folder
    pending: dict[str, tuple[str, list]] = {}
    with path.open(errors="replace") as f:
        for line in f:
            ev, blocks = _blocks(line)
            for b in blocks:
                if ev.get("type") == "assistant" and b.get("type") == "tool_use":
                    seen = True
                    who, args = ev.get("parent_tool_use_id"), b.get("input")
                    name = str(b.get("name") or "")
                    targets, folders[who] = _targets(name, args if isinstance(args, dict) else {}, places,
                                                     folders.get(who, places.start))
                    pending[str(b.get("id"))] = (name, targets)
                elif ev.get("type") == "user" and b.get("type") == "tool_result":
                    name, targets = pending.pop(str(b.get("tool_use_id")), ("", []))
                    # a failed command line still printed what it read; a failed Read or Grep read nothing
                    if targets and (name == "Bash" or not b.get("is_error")):
                        _add(got, places, targets, _text(b.get("content")), bool(b.get("is_error")))
    return got if seen else None


def _add(got: Read, places: _Places, targets: list, text: str, failed: bool) -> None:
    """One result that holds several files is shared evenly between them."""
    kinds = [places.kind(t) if t is not None else ("", "") for t in targets]
    tokens = estimate_tokens(text)
    brain = sum(k == "brain" for k, _ in kinds)
    code = sum(k == "code" for k, _ in kinds)
    got.brain_tokens += round(tokens * brain / len(targets))
    got.code_tokens += round(tokens * code / len(targets))
    if not text or failed:
        return
    for target, (kind, folder) in zip(targets, kinds):
        if kind == "brain":
            got.notes += [n for n in places.notes(target, folder) if n not in got.notes]


def _average(rows: list[dict]) -> dict | None:
    if not rows:
        return None
    n = len(rows)
    return {"runs": n, "brain_tokens": round(sum(r["brain_tokens"] for r in rows) / n),
            "code_tokens": round(sum(r["code_tokens"] for r in rows) / n),
            "notes_opened": round(sum(len(r["notes"]) for r in rows) / n, 1)}


def report(store, now: dt.datetime | None = None) -> list[dict]:
    """Per role with a recorded run in the last two windows: the averages per run of each window, or None."""
    now = now or dt.datetime.now(dt.timezone.utc)
    week = dt.timedelta(days=DAYS)
    rows = store.brain_runs_since((now - 2 * week).isoformat(timespec="seconds"))
    split = (now - week).isoformat(timespec="seconds")
    return [{"role": role,
             "recent": _average([r for r in rows if r["role"] == role and r["started_at"] >= split]),
             "previous": _average([r for r in rows if r["role"] == role and r["started_at"] < split])}
            for role in sorted({r["role"] for r in rows})]


def rows(roles: list[dict]) -> list[tuple]:
    """The table rows of `report`, one per role and window."""
    out = []
    for r in roles:
        for key, label in _WINDOWS:
            a = r[key]
            out.append((r["role"], label, a["runs"], human(a["brain_tokens"]), human(a["code_tokens"]),
                        f"{a['notes_opened']:.1f}") if a else (r["role"], label, 0, "-", "-", "-"))
    return out
