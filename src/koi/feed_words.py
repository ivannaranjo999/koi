"""One tool call of an agent as a plain sentence (pure, no AI). `koi.feed` groups them; every surface shows this text."""

from __future__ import annotations

import difflib
import json
import posixpath
import re
from dataclasses import dataclass, field

from koi import feed_shell, refusals

RAW_MAX = 2000  # characters of the raw command or output kept behind "details"
DIFF_MAX, DIFF_LINE = 40, 200  # the newest diff lines kept of one edit, and the characters of each
_RUN = r"(?:^/work|/runs/[^/]+)/"  # the folder of a run: in a container, or on the host
_RUN_DIR = re.compile(_RUN + r"(ctx|out)(?:/|$)")
_RUN_ROOT = re.compile(r"^(?:/.*?)??" + _RUN + r"(.*)$", re.S)
_REPORT = re.compile(r"/out/(handoff\.md|result\.json|brain/|tickets/|project-summary\.md)")
_COUNT = re.compile(r"\b([1-9]\d*) (passed|failed|errors?)\b")  # "3 skipped" or "0 passed" alone is no result
_PASSED = re.compile(r"^(?:ok|OK|PASS|PASSED)\b", re.M)  # go test, unittest, jest: passed, without a count
_TELLING = re.compile(r"error|fail|not found|denied|no such|cannot|can't|invalid|refused|must ", re.I)
_TAGS = re.compile(r"</?tool_use_error>")
GROUPS = {"read", "search", "list", "edit", "git", "web"}  # neighbours of these kinds become one line


@dataclass
class Action:
    kind: str  # read | search | list | edit | test | commit | git | shot | install | web | other
    targets: list[str] = field(default_factory=list)
    phase: str = ""  # ticket | explore | edit | test | commit | handoff | "" (says nothing about the phase)
    label: str = ""  # kind other: the sentence itself
    added: int | None = None
    removed: int | None = None
    counts: str = ""  # tests: "812 passed, 2 failed"
    note: str = ""  # commit message, "nothing found"
    error: bool = False
    why: str = ""  # one line, only with error
    refused: bool = False  # an error too: the tool did not run the call, because the role may not make it
    pending: bool = False  # no answer yet
    raw: list[str] = field(default_factory=list)
    times: int = 1
    done: bool = False  # answered; a run that ended can leave calls that never were
    shell: bool = False  # guessed from a shell command
    diff: list[str] = field(default_factory=list)  # edits: `+`, `-` and ` ` lines, capped; empty = the tool does not say
    tested: tuple[int | None, int | None] | None = None  # tests: (failed, passed), None = not reported


def clip(text: object, limit: int = 160) -> str:
    line = " ".join(str(text).split())
    return line if len(line) <= limit else line[:limit - 3] + "..."


def as_dict(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def result_text(content: object) -> str:
    """The text of a tool result: a string, or a list of blocks."""
    if isinstance(content, list):
        return "\n".join(str(b.get("text") or "") for b in content if isinstance(b, dict))
    return content if isinstance(content, str) else "" if content is None else json.dumps(content, ensure_ascii=False)


def _cut(text: str) -> str:
    return text if len(text) <= RAW_MAX else text[:RAW_MAX] + f"\n[{len(text) - RAW_MAX} more characters]"


def phase_of(kind: str, targets: list[str]) -> str:
    """Where the action belongs; the run's own folders (ctx/, out/) tell the ticket and the handoff apart."""
    own = [m.group(1) for t in targets if (m := _RUN_DIR.search(t))]
    if kind == "edit":
        if len(own) < len(targets) or not targets:
            return "edit"
        return "handoff" if any(_REPORT.search(t) for t in targets) else ""
    if kind == "read" and "ctx" in own:
        return "ticket"
    return {"read": "explore", "search": "explore", "list": "explore", "test": "test", "commit": "commit"}.get(kind, "")


def project_path(path: str) -> str | None:
    """The path of a file relative to the repository; as it is when it lies outside the run, None in the run's own folders."""
    path = posixpath.normpath(path)
    if path.startswith("../"):  # the agent works in repo/, beside ctx/ and out/
        return None
    inside = _RUN_ROOT.match(path)
    if not inside:
        return path
    folder, _, rest = inside.group(1).partition("/")
    return rest or None if folder == "repo" else None


def _diff(old: str, new: str) -> list[str]:
    lines = list(difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=0))[2:]
    return [x for x in lines if x[:1] in ("+", "-")]


def _changed(action: Action, lines: list[str]) -> None:
    """Save the size of an edit and its newest diff lines."""
    action.added, action.removed = sum(x.startswith("+") for x in lines), sum(x.startswith("-") for x in lines)
    shown = [x for x in lines if x[:1] in ("+", "-", " ")][-DIFF_MAX:]
    action.diff = [x if len(x) <= DIFF_LINE else x[:DIFF_LINE] + "..." for x in shown]


def _edit(name: str, args: dict) -> Action:
    path = str(args.get("file_path") or args.get("notebook_path") or "a file")
    action = Action("edit", [path])
    if name == "Write":
        _changed(action, ["+" + x for x in str(args.get("content") or "").splitlines()])
    elif name != "NotebookEdit":
        edits = args.get("edits") if isinstance(args.get("edits"), list) else [args]
        _changed(action, [x for e in edits for x in _diff(str(as_dict(e).get("old_string") or ""),
                                                          str(as_dict(e).get("new_string") or ""))])
    return action


def _programs(names: list[str]) -> str:
    """`git push and node`; a script typed on the command line is just that."""
    names = ["a Python script" if re.match(r"^python[\d.]*$", n) else n for n in names]
    return " and ".join(names) if len(names) < 3 else f"{', '.join(names[:2])} and {len(names) - 2} more"


def _shell(args: dict) -> Action:
    command = str(args.get("command") or "")
    got = feed_shell.describe(command)
    action = Action(got.kind, got.targets, raw=[_cut(command)], shell=True)
    if got.kind == "other":
        said = str(args.get("description") or "").strip()  # the agent's own words are better than a program name
        action.label = clip(said, 120) if said else f"Ran {_programs(got.targets)}"
    return action


def _other(name: str, args: dict) -> Action:
    if name.startswith("mcp__"):
        _, server, tool = (name.split("__", 2) + ["", ""])[:3]
        return Action("other", label=f"Used {server}: {tool.replace('_', ' ')}")
    said = clip(args.get("description") or args.get("skill") or args.get("query") or "", 100)
    label = {"Task": "Started a helper agent", "Agent": "Started a helper agent", "Skill": "Used a skill",
             "TodoWrite": "Updated its to-do list", "ToolSearch": "Looked up its tools"}.get(name, f"Used {name or 'a tool'}")
    return Action("other", label=f"{label}: {said}" if said else label)


def start(name: str, args: object) -> Action:
    """The action of a tool call, before its answer is known."""
    args = as_dict(args)
    if name == "Bash":
        action = _shell(args)
    elif name == "Read":
        action = Action("read", [str(args.get("file_path") or "a file")])
    elif name == "Grep":
        action = Action("search", [str(args.get("pattern") or "")])
    elif name in ("Glob", "LS"):
        action = Action("list")
    elif name in ("Edit", "MultiEdit", "Write", "NotebookEdit"):
        action = _edit(name, args)
    elif name == "WebSearch":
        action = Action("web", [f"\"{clip(args.get('query') or '', 80)}\""])
    elif name == "WebFetch":
        action = Action("web", [re.sub(r"^https?://([^/]+).*$", r"\1", str(args.get("url") or "a page"))])
    else:
        action = _other(name, args)
    action.raw = action.raw or [_cut(f"{name} {json.dumps(args, ensure_ascii=False)}")]
    action.phase, action.pending = phase_of(action.kind, action.targets), True
    return action


def _why(text: str) -> str:
    lines = [x.strip() for x in _TAGS.sub("", text).splitlines() if x.strip()]
    lines = [x for x in lines if not re.match(r"^Exit code \d+$", x)] or lines
    telling = [x for x in lines if _TELLING.search(x)]
    return clip((telling or lines or ["no reason given"])[-1 if telling else 0])


def _finish_test(action: Action, text: str) -> None:
    summary = next((x for x in reversed(text.splitlines()) if _COUNT.search(x)), "")
    counts = dict.fromkeys(("passed", "failed", "errors"), 0)
    for n, word in _COUNT.findall(summary):
        counts["errors" if word.startswith("error") else word] = int(n)
    action.counts = ", ".join(f"{n} {word[:-1] if word == 'errors' and n == 1 else word}" for word, n in counts.items() if n)
    if counts["failed"] or counts["errors"]:
        action.error = True
    elif re.search(r"^(--- FAIL|FAIL\b)", text, re.M) and not counts["passed"]:  # go test, jest
        action.error = True
    elif not counts["passed"] and re.search(r"^(E   |ERROR\b)", text, re.M):  # pytest could not start; `| tail` hid its exit code
        action.error = True
    if summary:
        action.tested = (counts["failed"] + counts["errors"], counts["passed"])
    elif action.error:
        action.tested = (None, None)
    elif _PASSED.search(text) and not re.search(r"^not ok\b", text, re.M):
        action.tested = (0, None)
    if action.error:
        first = re.search(r"^(?:FAILED|ERROR|--- FAIL:?|FAIL|●)\s+(.+)$", text, re.M)
        action.why = clip(first.group(1)) if first else _why(text)


def finish(action: Action, content: object, is_error: bool, extra: object = None, *, refused: bool = False, role: str = "") -> None:
    """Add the answer of the call: counts, what went wrong. `refused`: the tool said that it did not run the call."""
    text, extra = result_text(content), as_dict(extra)
    action.pending, action.done, action.error = False, True, bool(is_error)
    if action.error and (refused or refusals.is_refusal(text)):  # its words ask for an approval nobody can give: left out
        action.refused, action.why = True, refusals.why(role)
        return
    if action.error and action.kind in ("search", "git", "list") and re.fullmatch(r"\s*(Exit code 1)?\s*", text):
        action.error, action.note = False, "nothing found" if action.kind == "search" else ""  # grep's way to say no match
    if action.kind == "test":
        _finish_test(action, text)
    elif action.error:
        action.why = _why(text)
    elif action.kind == "commit":
        said = re.search(r"^\[[^\]\n]+\] (.+)$", text, re.M)
        action.note = clip(said.group(1), 120) if said else ""
    elif action.kind == "edit" and isinstance(extra.get("structuredPatch"), list) and extra["structuredPatch"]:
        lines = [str(x) for hunk in extra["structuredPatch"] for x in as_dict(hunk).get("lines") or []]
        _changed(action, lines)
    if action.error and text.strip():
        action.raw.append(_cut(text.strip()))


def merge(a: Action, b: Action) -> Action:
    """Two neighbours of one kind as one action."""
    known = [x for x in (a, b) if x.added is not None]
    return Action(a.kind, a.targets + b.targets, a.phase, added=sum(x.added or 0 for x in known) if known else None,
                  removed=sum(x.removed or 0 for x in known) if known else None, raw=a.raw + b.raw, times=a.times + b.times)


def _files(targets: list[str]) -> str:
    names = [posixpath.basename(p.rstrip("/")) or p for p in dict.fromkeys(targets)]
    return "files" if not names else " and ".join(names) if len(names) < 3 else f"{len(names)} files"


def _refused(a: Action) -> str:
    """The line of a call the tool did not run: nothing was read, tested or changed."""
    if a.kind == "other":
        return f"Tried to run {a.label[4:]}" if a.label.startswith("Ran ") else a.label
    pattern = clip(a.targets[0], 80) if a.kind == "search" and a.targets else ""
    return "Tried to " + {
        "read": f"read {_files(a.targets)}", "edit": f"edit {_files(a.targets)}",
        "search": f"search for {pattern}" if pattern else "search the code", "test": "run the tests", "commit": "commit",
        "web": f"look at the web: {', '.join(a.targets[:3])}", "list": "list files", "git": "look at the git changes",
        "shot": "take a screenshot", "install": "install packages"}[a.kind]


def sentence(a: Action) -> str:
    """The one line people read, in the past, or in the present while the call still runs."""
    now = a.pending
    if a.refused:
        return _refused(a)
    if a.kind == "read":
        return f"{'Reading' if now else 'Read'} {_files(a.targets)}"
    if a.kind == "edit":
        size = f" (+{a.added} -{a.removed})" if a.added is not None and not a.error else ""
        return f"{'Editing' if now else 'Tried to edit' if a.error else 'Edited'} {_files(a.targets)}{size}"
    if a.kind == "search":
        found = list(dict.fromkeys(t for t in a.targets if t))
        what = f" for {clip(found[0], 80)}" if len(found) == 1 else f" for {len(found)} things" if found else " the code"
        return f"{'Searching' if now else 'Searched'}{what}" + (f": {a.note}" if a.note else "")
    if a.kind == "web":
        return f"{'Looking' if now else 'Looked'} at the web: {', '.join(list(dict.fromkeys(a.targets))[:3])}"
    if a.kind == "test":
        return "Running the tests" if now else "Ran the tests" + (f": {a.counts}" if a.counts else ": failed" if a.error else "")
    if a.kind == "commit":
        return "Committing" if now else "Tried to commit" if a.error else "Committed" + (f": {a.note}" if a.note else " the changes")
    now_past = {"list": ("Listing files", "Listed files"), "git": ("Looking at the git changes", "Looked at the git changes"),
                "shot": ("Taking a screenshot", "Took a screenshot"), "install": ("Installing packages", "Installed packages")}
    return now_past[a.kind][0 if now else 1] if a.kind in now_past else a.label
