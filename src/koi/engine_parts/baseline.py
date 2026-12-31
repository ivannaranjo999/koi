"""Old failures of the target branch: in a small-changes project a merge, a hotfix and a release are held up only by
failures they add.

    merged code fails -> no record of the target branch? test it once -> compare -> land, send back, or ask a person

The target is the branch each merges into: the work branch, or the release branch for a hotfix and a release. A test
sweep saves the record too and files only what it did not have. The rules and sentences are in `old_failures.py`; who
calls this: `merge.py`, `hotfix.py`, `releasing.py`, `idle.py` and `run_start.py`."""

from __future__ import annotations

import json
import shutil
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from koi import failed_tests, gitworkspace, old_failures, project_kind, sweep
from koi.board import Ticket

MERGE_KEYS = ("info", "base", "timings", "related_first")  # what a further run of the same merge needs


class BaselineMixin:
    def _output_kept(self) -> dict:
        """The argument of `run_command` for a merge test: comparing needs the whole output, not only its end."""
        return {"keep": old_failures.OUTPUT_KEPT} if project_kind.small(self.cfg) else {}

    def _old_failures(self, sha: str | None, branch: str | None = None) -> old_failures.Outcome | None:
        """What is known about this commit of `branch` (default: the work branch)."""
        if not project_kind.small(self.cfg):
            return None
        saved = self.store.get(old_failures.key(branch or self.cfg.git.work_branch))
        return old_failures.load(saved, sha, self.cfg.commands.verify or "")

    def _save_failures(self, sha: str, outcome: old_failures.Outcome, branch: str | None = None,
                       command: str | None = None) -> None:
        branch, command = branch or self.cfg.git.work_branch, command or self.cfg.commands.verify
        if project_kind.small(self.cfg) and command:
            self.store.set(old_failures.key(branch), old_failures.dump(sha, command, outcome))
            self.store.set(old_failures.not_run_key(branch), None)

    def _note_not_run(self, branch: str, sha: str, code: int, command: str) -> None:
        """For `koi doctor`: the command does not start. The record stays: it says what failed when it did."""
        if code in old_failures.CANNOT_START:
            self.store.set(old_failures.not_run_key(branch), old_failures.dump(sha, command, old_failures.Outcome(code)))

    def _base_run(self, ws: Path, base: str, name: str) -> Callable[[], tuple[int, str]]:
        """A run of the whole test command on the commit `base`, for a worker thread: it uses no board or store."""
        runner, repo, kept, base_ws = self.runner, self.cfg.repo, self._output_kept(), Path(f"{ws}-base")
        timeout = self.cfg.git.verify_timeout_min * 60
        cmd, cpus = self._verify_plan(ws, related=False)

        def run() -> tuple[int, str]:
            shutil.rmtree(base_ws, ignore_errors=True)
            try:
                gitworkspace.prepare_workspace(repo, base_ws, base, None)
                return runner.run_command(base_ws, cmd, timeout, name=name, cpus=cpus, **kept)
            finally:
                shutil.rmtree(base_ws, ignore_errors=True)
        return run

    # ------------------------------------------------------------ a merge or a hotfix
    def _target(self, ctx: dict) -> str:
        """The branch it merges into: `rel` is only there for a hotfix."""
        return ctx.get("rel") or self.cfg.git.work_branch

    def _submit_baseline(self, t: Ticket, members: list[Ticket], ctx: dict, code: int, output: str) -> None:
        """Test the target branch itself in the background; `ctx["merged"]` keeps the merge's own result meanwhile."""
        base, branch = ctx["base"], self._target(ctx)
        run = self._base_run(ctx["ws"], base, f"merge-{t.id}")
        self._merges[t.id] = {**ctx, "merged": (code, output), "verify_t0": time.monotonic()}
        self.background.submit(f"merge:{t.id}", run, label="target branch tests", ticket_id=t.id)
        self.store.event("merge", f"tests failed on the merge, testing {branch} ({base[:8]}) without it", t.id)
        for m in members:
            self.board.update(m.id, log=f"merging: tests failed, checking whether they already fail on {branch}")

    def _ask_about_failures(self, t: Ticket, why: str, branch: str) -> None:
        self._needs_human(self.board.get(t.id), old_failures.undecided(why, branch))

    def _settle_failures(self, t: Ticket, members: list[Ticket], ctx: dict, code: int,
                         output: str) -> tuple[int, str] | None:
        """The result of the merged code, with `ctx["verdict"]` set when the target branch fails too. None: the merge
        waits for another run, or a person decides."""
        branch = self._target(ctx)
        if ctx["rerun"]:
            if (v := ctx.get("verdict")) and code not in (old_failures.TIMED_OUT, old_failures.NOT_RUN):
                ctx["verdict"] = v = v.rerun(code == 0, failed_tests.pytest_names(failed_tests.clean(output)))
                if v.unknown:
                    self._ask_about_failures(t, v.unknown, branch)
                    return None
            return code, output
        if "merged" in ctx:  # this was the run of the target branch
            if not self._baseline_known(t, ctx, code, output):
                return None
            code, output = ctx.pop("merged")
        if not project_kind.small(self.cfg):
            return code, output
        if code in (0, old_failures.TIMED_OUT, old_failures.NOT_RUN):  # nothing about the tests: `_complete_*` knows what to do
            return code, output
        base = self._old_failures(ctx["base"], branch)
        if base is None:
            self._submit_baseline(t, members, ctx, code, output)
            return None
        if base.code and ctx["related_first"]:  # only the related tests ran: not comparable
            keep = {k: ctx[k] for k in MERGE_KEYS if k != "related_first"}
            self._submit_verify("merge", t, ctx["ws"], ctx["remote"], members=members, **keep)
            return None
        verdict = old_failures.judge(base, code, output, ctx["ws"])
        if verdict and verdict.unknown:
            self._ask_about_failures(t, verdict.unknown, branch)
            return None
        ctx["verdict"] = verdict
        return code, output

    def _baseline_known(self, t: Ticket, ctx: dict, code: int, output: str) -> bool:
        """Save what the target branch's own run said. False when it said nothing."""
        if code != 0 and self._infra_command(code, output, t.id):
            self.store.event("runner_gate", "the target branch could not be tested (Docker); the merge waits", t.id)
            return False  # stays ready_to_merge, as when the merge tests cannot start
        branch = self._target(ctx)
        if why := self._base_tested(ctx["ws"], ctx["base"], branch, code, output):
            self._ask_about_failures(t, why, branch)
            return False
        return True

    def _base_tested(self, ws: Path, base: str, branch: str, code: int, output: str) -> str:
        """Save what a `_base_run` said about `branch`, or return why it says nothing about its tests."""
        if why := old_failures.untested(code, self.cfg.git.verify_timeout_min):
            self._note_not_run(branch, base, code, self.cfg.commands.verify or "")
            return why
        self._save_failures(base, old_failures.read(code, output, f"{ws}-base"), branch)
        return ""

    # ------------------------------------------------------------ a release
    def _release_test(self, job: dict) -> Callable[[], tuple]:
        """The tests of a prepared release, for a worker thread: (exit code, output) and, when they fail and nothing is
        known about the release branch, the same of that branch."""
        ws, runner, timeout = job["ws"], self.runner, self.cfg.git.verify_timeout_min * 60
        # same CPUs and xdist as a merge verify (the whole suite, not related-first): serial on an
        # agent's CPUs this took ~9 min on koi itself
        cmd, cpus = self._verify_plan(ws, related=False)
        kept, base_run = self._output_kept(), self._base_run(ws, job["base"], "release")
        compares = project_kind.small(self.cfg) and job["old"] is None

        def run() -> tuple:
            code, output = runner.run_command(ws, cmd, timeout, name="release", cpus=cpus, **kept)
            if compares and 0 < code < old_failures.TIMED_OUT:
                return code, output, base_run()
            return code, output
        return run

    def _release_verdict(self, job: dict, code: int, output: str,
                         base_run: tuple[int, str] | None) -> old_failures.Verdict | None:
        """What is new in a release that fails; raises when koi cannot tell. None: every failure counts."""
        from koi.release import ReleaseError

        branch, base = job["branches"][0], job["old"]
        if not 0 < code < old_failures.TIMED_OUT or not (base or base_run):  # neither: not a small-changes project
            return None
        why = self._base_tested(job["ws"], job["base"], branch, *base_run) if base_run else ""
        if not why:
            base = base or old_failures.read(*base_run, f"{job['ws']}-base")
            verdict = old_failures.judge(base, code, output, job["ws"])
            why = verdict.unknown if verdict else ""
        if why:
            raise ReleaseError(f"{old_failures.undecided(why, branch)}; nothing was published")
        return verdict

    # ------------------------------------------------------------ a test sweep
    def _sweep_failures(self, branch: str, sha: str, command: str, res: Any) -> list[str] | None:
        """The failures a sweep may file a ticket for. In a small-changes project it saves the record of the branch, and
        only what that did not have before counts; None: it was the first, or says nothing, so it files nothing."""
        if not project_kind.small(self.cfg):
            return res.failing
        first = res.first
        if not res.ok and first.code >= old_failures.NOT_RUN:
            self._note_not_run(branch, sha, first.code, command)
            return None
        after = old_failures.settled(first, res.ok, res.flaky)
        if after is None:
            return []
        before = old_failures.last(self.store.get(old_failures.key(branch)), command)
        self._save_failures(sha, after, branch, command)
        if before is None:
            if after.code:
                self.store.event("sweep", f"{branch}@{sha[:8]}: {old_failures.recorded(after)}")
            return None
        verdict = old_failures.added(before[1], after)
        if verdict.unknown:
            self.store.event("sweep", f"{branch}@{sha[:8]}: no ticket, koi cannot tell what is new: {verdict.unknown}")
        now = after.ids or ([sweep.SUITE] if after.code else [])
        new = [i for i in now if i in verdict.new] if after.ids else now if verdict.new else []
        waited = json.loads(self.store.get(old_failures.unfiled_key(branch)) or "[]")
        return [i for i in now if i in new or i in waited]

    def _keep_unfiled(self, branch: str, names: list[str]) -> None:
        """New failures whose ticket had to wait are in the record now: the next sweep has to know them."""
        if project_kind.small(self.cfg):
            self.store.set(old_failures.unfiled_key(branch), json.dumps(names) if names else None)

    # ------------------------------------------------------------ an agent run
    def _tell_old_failures(self, t: Ticket, ctx: Path, root: str) -> str:
        """The prompt line about the failures of the branch the ticket starts from, with the full list in `ctx/`."""
        g = self.cfg.git
        branch = g.release_branch if self._hotfix_lane(t) else g.work_branch
        found = old_failures.last(self.store.get(old_failures.key(branch)), self.cfg.commands.verify or "")
        if not project_kind.small(self.cfg) or not found or not found[1].code:
            return ""
        sha, outcome = found
        try:
            (ctx / "old-failures.md").write_text(old_failures.listing(outcome, sha, branch), encoding="utf-8")
        except OSError as e:  # context is a bonus, never stops a run
            self.store.event("stage_context_error", f"could not write the old failures: {e}", t.id)
            return ""
        return old_failures.prompt_line(outcome, sha, branch, f"{root}/ctx/old-failures.md")
