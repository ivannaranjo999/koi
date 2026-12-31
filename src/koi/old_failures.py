"""Which failures of a merge are old: they are on the target branch already (pure, no AI).

One record per branch, in the state key `old_failures:<branch>`: what `commands.verify` said about one commit of it.
`compare` holds the merged code against that record, and every sentence about the answer is built here.
`engine_parts/baseline.py` acts on it."""

from __future__ import annotations

import json
from collections.abc import Collection
from dataclasses import asdict, dataclass, field, replace

from koi import failed_tests

OUTPUT_KEPT = 2_000_000  # characters of test output that are compared; a run that prints more is not compared
NOT_RUN = 125  # exit codes from here on: the command did not start, or was killed
SHOWN = 5  # names in one sentence
LISTED = 30  # names in a handoff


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


def dump(sha: str, command: str, outcome: Outcome) -> str:
    return json.dumps({"sha": sha, "command": command, **asdict(outcome)})


def load(text: str | None, sha: str | None, command: str) -> Outcome | None:
    """The record, when it is about this commit and this command."""
    try:
        data = json.loads(text or "null")
        if not data or data.pop("sha") != sha or data.pop("command") != command:
            return None
        return Outcome(**data)
    except (ValueError, TypeError, KeyError, AttributeError):
        return None  # unreadable: the branch is tested again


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
