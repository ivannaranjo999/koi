"""Test sweep core (pure, no AI): run a test command, rerun failures to tell failing from flaky."""

from __future__ import annotations

import re
import shlex
import time
from collections.abc import Collection
from dataclasses import dataclass, field
from typing import Any

from koi import failed_tests, fixed_values, old_failures

SUITE = "<suite>"
MAX_COMMAND = 100_000  # characters; Linux takes no argument above 128 KiB


@dataclass
class SweepResult:
    ok: bool
    failing: list[str] = field(default_factory=list)
    flaky: list[str] = field(default_factory=list)
    output_tail: str = ""
    duration_s: float = 0.0
    command: str = ""
    timed_out: bool = False
    first: old_failures.Outcome = old_failures.GREEN  # what the first run, of everything, said


def parse_failures(output: str, code: int = 1) -> list[str]:
    """The failing tests the output names, by pytest id when it has some. Exit != 0 with none found = `<suite>`."""
    ids = failed_tests.pytest_ids(output) or failed_tests.names(output)
    if not ids and code != 0:
        return [SUITE]
    return ids


def rerun_command(command: str, ids: list[str]) -> str:
    """Pytest-style commands get the ids appended; anything else, or too many ids, reruns whole."""
    if not ids or SUITE in ids or "pytest" not in command:
        return command
    again = command + " " + " ".join(shlex.quote(i) for i in ids)
    return again if len(again) <= MAX_COMMAND else command


_SUMMARY = re.compile(r"\b\d+ (?:passed|failed|errors?)\b.* in [\d.]+s")


def confirm_command(command: str, output: str, related_first: bool, most: int = 5,
                    full: str | None = None, only: Collection[str] | None = None) -> tuple[str, list[str]] | None:
    """(command, test ids) that runs only the failed tests of a verify again: passing means the whole verify is green.
    When the full suite did not finish (the related tests failed before it, or pytest stopped early) it runs again
    too, as `full` (default `command`; e.g. the parallel form). None when a rerun proves nothing: not one plain pytest command, no test names, or more than `most` failed.
    `only`: just these failures count, because the suite itself is known to fail: it never runs again."""
    known = failed_tests.pytest_ids(output)
    if only is not None:
        known = [i for i in failed_tests.pytest_names(failed_tests.clean(output)) if i in only]
        if len(known) != len(only):
            return None  # another tool failed too
    ids = known or [SUITE]
    parts = command.split("&&")
    plain = "pytest" in parts[-1] and not any("pytest" in p for p in parts[:-1]) and not re.search(r"[;|\n]", command)
    if not plain or SUITE in ids or len(ids) > most:
        return None
    again = rerun_command(command, ids)
    finished = only is not None or not failed_tests.stopped_early(output) and (not related_first or len(_SUMMARY.findall(output)) > 1)
    return (again if finished else f"{again} && {full or command}"), ids


def fingerprint(branch: str, test_id: str) -> str:
    return f"sweep:{branch}:{test_id}"


def sweep(runner: Any, ws: Any, command: str, timeout_s: int, full: str | None = None,
          cpus: str | None = None, keep: int | None = None) -> SweepResult:
    """Run `command`; rerun failing ids up to `fixed_values.SWEEP_RERUNS` times. All failed = failing, any pass = flaky.
    `full` is the form of the whole run (default `command`; e.g. the parallel one).
    `keep`: characters of output to read (default: the runner's own limit)."""
    t0 = time.monotonic()
    kept = {"keep": keep} if keep else {}
    code, out = runner.run_command(ws, full or command, timeout_s, cpus=cpus, **kept)
    first = old_failures.read(code, out, ws)
    tail = out[-3000:]
    if code == 0:
        return SweepResult(True, [], [], tail, time.monotonic() - t0, command)
    failing = parse_failures(out, code)
    if code == 124:  # timeout: nothing to rerun
        return SweepResult(False, failing, [], tail, time.monotonic() - t0, command, timed_out=True, first=first)
    flaky: list[str] = []
    for _ in range(fixed_values.SWEEP_RERUNS):
        if not failing:
            break
        rcode, rout = runner.run_command(ws, rerun_command(command, failing), timeout_s, **kept)
        tail = rout[-3000:]
        if rcode == 0:
            still: list[str] = []
        elif rcode == 124 or SUITE in failing:
            continue
        else:
            still = [i for i in parse_failures(rout, rcode) if i in failing] or failing
        flaky += [i for i in failing if i not in still]
        failing = still
    return SweepResult(not failing, failing, flaky, tail, time.monotonic() - t0, command, first=first)
