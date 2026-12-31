"""Old failures of the target branch: in a small-changes project a merge is held up only by failures it adds.

    merged code fails -> no record of the target branch? test it once -> compare -> land, send back, or ask a person

The rules and sentences are in `old_failures.py`; the merge itself is in `merge.py` and `merge_complete.py`."""

from __future__ import annotations

import shutil
import time
from pathlib import Path

from koi import failed_tests, gitworkspace, old_failures, project_kind
from koi.board import Ticket

MERGE_KEYS = ("info", "base", "timings", "related_first")  # what a further run of the same merge needs


class BaselineMixin:
    def _output_kept(self) -> dict:
        """The argument of `run_command` for a merge test: comparing needs the whole output, not only its end."""
        return {"keep": old_failures.OUTPUT_KEPT} if project_kind.small(self.cfg) else {}

    def _old_failures(self, sha: str | None) -> old_failures.Outcome | None:
        """What is known about this commit of the work branch."""
        if not project_kind.small(self.cfg):
            return None
        saved = self.store.get(old_failures.key(self.cfg.git.work_branch))
        return old_failures.load(saved, sha, self.cfg.commands.verify or "")

    def _save_failures(self, sha: str, outcome: old_failures.Outcome) -> None:
        if project_kind.small(self.cfg) and self.cfg.commands.verify:
            self.store.set(old_failures.key(self.cfg.git.work_branch),
                           old_failures.dump(sha, self.cfg.commands.verify, outcome))

    def _submit_baseline(self, t: Ticket, members: list[Ticket], ctx: dict, code: int, output: str) -> None:
        """Test the target branch itself in the background; `ctx["merged"]` keeps the merge's own result meanwhile."""
        ws, name, runner, repo, kept = ctx["ws"], f"merge-{t.id}", self.runner, self.cfg.repo, self._output_kept()
        base, timeout = ctx["base"], self.cfg.git.verify_timeout_min * 60
        base_ws = Path(f"{ws}-base")
        cmd, cpus = self._verify_plan(ws, related=False)

        def run() -> tuple[int, str]:
            shutil.rmtree(base_ws, ignore_errors=True)
            try:
                gitworkspace.prepare_workspace(repo, base_ws, base, None)
                return runner.run_command(base_ws, cmd, timeout, name=name, cpus=cpus, **kept)
            finally:
                shutil.rmtree(base_ws, ignore_errors=True)

        self._merges[t.id] = {**ctx, "merged": (code, output), "base_ws": base_ws, "verify_t0": time.monotonic()}
        self.background.submit(f"merge:{t.id}", run, label="target branch tests", ticket_id=t.id)
        branch = self.cfg.git.work_branch
        self.store.event("merge", f"tests failed on the merge, testing {branch} ({base[:8]}) without it", t.id)
        for m in members:
            self.board.update(m.id, log=f"merging: tests failed, checking whether they already fail on {branch}")

    def _ask_about_failures(self, t: Ticket, why: str) -> None:
        self._needs_human(self.board.get(t.id), old_failures.undecided(why, self.cfg.git.work_branch))

    def _settle_failures(self, t: Ticket, members: list[Ticket], ctx: dict, code: int,
                         output: str) -> tuple[int, str] | None:
        """The result of the merged code, with `ctx["verdict"]` set when the target branch fails too. None: the merge
        waits for another run, or a person decides."""
        if ctx["rerun"]:
            if (v := ctx.get("verdict")) and code not in (124, old_failures.NOT_RUN):
                ctx["verdict"] = v = v.rerun(code == 0, failed_tests.pytest_names(failed_tests.clean(output)))
                if v.unknown:
                    self._ask_about_failures(t, v.unknown)
                    return None
            return code, output
        if "merged" in ctx:  # this was the run of the target branch
            if not self._baseline_known(t, ctx, code, output):
                return None
            code, output = ctx.pop("merged")
        if not project_kind.small(self.cfg):
            return code, output
        if code in (0, 124, old_failures.NOT_RUN):  # it says nothing about the tests: `_complete_merge` knows what to do
            return code, output
        base = self._old_failures(ctx["base"])
        if base is None:
            self._submit_baseline(t, members, ctx, code, output)
            return None
        if base.code == 0:
            return code, output  # everything that fails is new
        if ctx["related_first"]:  # only the related tests ran: not comparable
            keep = {k: ctx[k] for k in MERGE_KEYS if k != "related_first"}
            self._submit_verify("merge", t, ctx["ws"], ctx["remote"], members=members, **keep)
            return None
        verdict = old_failures.compare(base, old_failures.read(code, output, ctx["ws"]))
        if verdict.unknown:
            self._ask_about_failures(t, verdict.unknown)
            return None
        ctx["verdict"] = verdict
        return code, output

    def _baseline_known(self, t: Ticket, ctx: dict, code: int, output: str) -> bool:
        """Save what the target branch's own run said. False when it said nothing."""
        if code != 0 and self._infra_command(code, output, t.id):
            self.store.event("runner_gate", "the target branch could not be tested (Docker); the merge waits", t.id)
            return False  # stays ready_to_merge, as when the merge tests cannot start
        if code == 124:
            self._ask_about_failures(t, f"its tests timed out after {self.cfg.git.verify_timeout_min} min")
            return False
        if code >= old_failures.NOT_RUN:
            self._ask_about_failures(t, f"its tests could not run (exit code {code})")
            return False
        self._save_failures(ctx["base"], old_failures.read(code, output, ctx["base_ws"]))
        return True
