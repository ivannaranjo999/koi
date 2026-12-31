"""Which test failures are old: they are on the target branch already (pure, no AI).

One record per branch, in the state key `old_failures:<branch>`: what the test command said about one commit of it.
`compare` holds the code of a merge, hotfix or release against that record, `added` a test sweep; every sentence about
old failures (merge, prompt, `koi doctor`) is built here. `engine_parts/baseline.py` acts on it."""

from __future__ import annotations

import json
from collections.abc import Collection
from dataclasses import asdict, dataclass, field, replace

from koi import failed_tests

OUTPUT_KEPT = 2_000_000  # characters of test output that are compared; a run that prints more is not compared
TIMED_OUT = 124
NOT_RUN = 125  # exit codes from here on: the command did not start, or was killed
SHOWN = 5  # names in one sentence
LISTED = 30  # names in a handoff
CANNOT_START = (126, 127)  # the shell found no such command, or may not run it


@dataclass(frozen=True)
class Outcome:
    """What one run of the whole test command said."""

    code: int
    ids: list[str] = field(default_factory=list)
    lines: dict[str, int] = field(default_factory=dict)
    total: int = 0  # the numbers of failures it stated, added up
    stopped: bool = False  # it did not run everything
    cut: bool = False  # its output was too long to keep


GREEN = Outcome(0)


def read(code: int, output: str, ws: object = "") -> Outcome:
    """`ws`: the folder the command ran in, which differs from run to run."""
    if code == 0:
        return GREEN
    text = output.replace(str(ws), ".") if ws else output
    return Outcome(code, failed_tests.names(text), failed_tests.lines(text), failed_tests.total(text),
                   failed_tests.stopped_early(text), len(output) >= OUTPUT_KEPT)


# ------------------------------------------------------------------ the record
def key(branch: str) -> str:
    return f"old_failures:{branch}"


def not_run_key(branch: str) -> str:
    """The state key for a test command that could not start there, until it runs again."""
    return f"old_failures_not_run:{branch}"


def unfiled_key(branch: str) -> str:
    """The state key for new failures of a sweep whose ticket had to wait (`auto_ideas` limits)."""
    return f"old_failures_unfiled:{branch}"


def dump(sha: str, command: str, outcome: Outcome) -> str:
    return json.dumps({"sha": sha, "command": command, **asdict(outcome)})


def last(text: str | None, command: str) -> tuple[str, Outcome] | None:
    """The record and its commit, when it is about this command (`""`: any): what failed there the last time."""
    try:
        data = json.loads(text or "null")
        sha, tested = data.pop("sha"), data.pop("command")
        return (sha, Outcome(**data)) if command in ("", tested) else None
    except (ValueError, TypeError, KeyError, AttributeError):
        return None  # unreadable: the branch is tested again


def load(text: str | None, sha: str | None, command: str) -> Outcome | None:
    """The record, when it is about this commit and this command."""
    found = last(text, command)
    return found[1] if found and found[0] == sha else None


# ------------------------------------------------------------------ the answer
@dataclass(frozen=True)
class Verdict:
    after: Outcome  # of the merged code: what is known about the target branch once this has landed
    new: tuple[str, ...] = ()  # tests, or failure lines when the tool names no tests
    old: tuple[str, ...] = ()
    unknown: str = ""  # why koi cannot tell
    doubt: str = ""  # why it could not tell if the new failures were not there

    @property
    def only_old(self) -> bool:
        return not self.new and not self.unknown

    def rerun(self, passed: bool, still: Collection[str]) -> Verdict:
        """The new failures ran once more, alone. `still`: the ones that failed again (none named = all of them)."""
        again = () if passed else tuple(i for i in self.new if i in still) or self.new
        ids = [i for i in self.after.ids if i not in self.new or i in again]
        return replace(self, new=again, unknown="" if again else self.doubt, after=replace(self.after, ids=ids) if ids else GREEN)


def compare(base: Outcome, merged: Outcome) -> Verdict:
    """`base`: the target branch, which fails. `merged`: the same with the ticket, which fails too."""
    def unknown(why: str) -> Verdict:
        return Verdict(merged, unknown=why)

    if base.cut or merged.cut:
        return unknown("the tests print too much to compare")
    if merged.ids:
        old = tuple(i for i in merged.ids if i in base.ids)
        new = tuple(i for i in merged.ids if i not in base.ids)
        if new and not base.ids:
            return unknown("the tests of the target branch fail without naming a test")
        if new and base.stopped and not old:
            return unknown("the tests of the target branch stopped early, so these may have failed there too: "
                           + shown(new))
    else:
        if not merged.lines or not base.lines:
            return unknown("the output names no failure")
        old = tuple(x for x in merged.lines if x in base.lines)
        new = tuple(x for x in merged.lines if x not in base.lines)
        if not new and base.ids:
            return unknown("the output no longer names the tests that fail")
        if not new and (merged.total > base.total or any(n > base.lines[x] for x, n in merged.lines.items())):
            return unknown("there are more failures than before, and the output does not name them")
    doubt = ""
    if merged.code > base.code:
        doubt = f"the tests end with exit code {merged.code} instead of {base.code}"
    elif merged.stopped and not base.stopped:
        doubt = "the tests stopped before they had all run"
    if doubt and not new:
        return unknown(doubt)
    return Verdict(merged, new, old, doubt=doubt)


def judge(base: Outcome, code: int, output: str, ws: object) -> Verdict | None:
    """The one decision for a merge, a hotfix and a release that fail. None: the target branch is green, so
    everything that fails is new."""
    return compare(base, read(code, output, ws)) if base.code else None


def untested(code: int, timeout_min: float) -> str:
    """Why a run of the target branch says nothing about its tests; "" when it does."""
    if code == TIMED_OUT:
        return f"its tests timed out after {timeout_min} min"
    return f"its tests could not run (exit code {code})" if code >= NOT_RUN else ""


# ------------------------------------------------------------------ a test sweep
def settled(first: Outcome, ok: bool, flaky: Collection[str]) -> Outcome | None:
    """What a sweep says about the branch: its first run without the tests that passed when run again. None: tests
    that never ran are hidden behind those."""
    ids = [i for i in first.ids if i not in flaky]
    if first.code and (ids or not ok):
        return replace(first, ids=ids)
    return None if first.stopped else GREEN


def added(before: Outcome, after: Outcome) -> Verdict:
    """What fails now and did not before."""
    if not after.code:
        return Verdict(after)
    if not before.code:
        return Verdict(after, tuple(after.ids) or tuple(after.lines) or ("the test command fails",))
    return compare(before, after)


# ------------------------------------------------------------------ the sentences
def shown(names: Collection[str], most: int = SHOWN) -> str:
    names = list(names)
    more = f" and {len(names) - most} more" if len(names) > most else ""
    return ", ".join(names[:most]) + more


def landed(v: Verdict, branch: str) -> str:
    """For the log and the notice of a merge that lands with old failures; empty when nothing failed."""
    if not v.after.code:
        return ""
    n = len(v.after.ids)
    text = (f"{n} test{'s' * (n != 1)} that already failed on {branch} still fail{'s' * (n == 1)}" if n
            else f"the tests fail as they already did on {branch}")
    return text + (". They stop at a failure, so new failures may be hidden behind it" if v.after.stopped else "")


def rejected(v: Verdict, command: str) -> str:
    """Why the ticket goes back."""
    what = "new test failure" if v.after.ids else "new failure line"
    return f"{len(v.new)} {what}{'s' * (len(v.new) != 1)} in `{command}` on the merged code: {shown(v.new)}"


def undecided(why: str, branch: str) -> str:
    """Why a person decides."""
    return f"the tests fail on the merged code and koi cannot tell whether they already failed on {branch}: {why}"


def work(v: Verdict, branch: str) -> str:
    """The part of the handoff that says what to fix and what not."""
    def bullets(names: tuple[str, ...]) -> str:
        more = [f"- and {len(names) - LISTED} more"] if len(names) > LISTED else []
        return "\n".join([*(f"- `{n}`" for n in names[:LISTED]), *more])

    text = f"\nNew failures, to be fixed:\n{bullets(v.new)}\n"
    if v.old and not v.after.ids:
        text += f"\nThe other failures in the output are on {branch} too. They are not part of this ticket, do not fix them.\n"
    elif v.old:
        text += f"\nAlready failing on {branch}, not part of this ticket, do not fix them:\n{bullets(v.old)}\n"
    if v.after.stopped:
        text += "\nThe tests stop at a failure, so more new failures may be hidden behind it.\n"
    return text


def recorded(o: Outcome) -> str:
    """The event of the first sweep of a branch."""
    return f"{_count(o)} in the first sweep: remembered as old failures, no ticket"


def _count(o: Outcome) -> str:
    n = len(o.ids)
    return f"{n} test{'s' * (n != 1)} failed" if n else "the tests failed (the output names none)"


def prompt_line(o: Outcome, sha: str, branch: str, path: str) -> str:
    """For the agent: which failures are not its work."""
    names = f": {shown(o.ids)}" if o.ids else ""
    return (f"- Old failures: {_count(o)} on {branch} ({sha[:8]}) before this ticket{names}. They failed before: do not "
            f"fix them unless the ticket asks. Full list: {path}")


def listing(o: Outcome, sha: str, branch: str) -> str:
    """The file `prompt_line` names."""
    what = "Tests" if o.ids else "Failure lines of the test command (it names no tests)"
    return "\n".join([f"# Old failures\n\n{what} on {branch} ({sha[:8]}), before this ticket:\n",
                      *(f"- `{n}`" for n in o.ids or o.lines)]) + "\n"


def doctor_line(o: Outcome, sha: str, branch: str) -> str:
    return f"{_count(o)} on {branch} ({sha[:8]}): old failures, only new ones block a merge or a release"


def cannot_start(o: Outcome, sha: str, branch: str) -> str:
    return f"the test command does not start on {branch} ({sha[:8]}, exit {o.code}), so no test ran"
