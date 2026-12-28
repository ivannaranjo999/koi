"""Approve stages in the engine (T-464): ask a person for an OK, then pass the ticket on or send the answer back.

`koi.gates` holds the question and records the decision; here only the ticket status follows from it. An answer is
feedback, not a failure: no bounce, no failed attempt, no loop and no judgement of the model that did the work.
"""

from __future__ import annotations

from koi import gates, gitops, ok_scope, push_text, ui_work
from koi.board import Ticket
from koi.engine_parts.common import BUILD_ROLES, _now
from koi.workflow import Stage


class ApprovalMixin:
    @property
    def approve_stages(self) -> tuple[str, ...]:
        return tuple(s.id for s in self.cfg.workflow.stages if s.kind == "approve")

    def approvals_tick(self) -> None:
        """Every tick. Never raises; one bad ticket does not stop the others, and its error is recorded once."""
        failed = self.__dict__.setdefault("_approval_errors", {})  # ticket id -> last error
        for t in self.board.tickets():
            try:
                self._approval(t)
                failed.pop(t.id, None)
            except Exception as e:  # noqa: BLE001
                error = f"could not handle the approval: {type(e).__name__}: {e}"
                if failed.get(t.id) != error:
                    failed[t.id] = error
                    self.store.event("approval_error", error, t.id)

    def _approval(self, t: Ticket) -> None:
        g = gates.current(t)
        if t.status not in self.approve_stages:
            if g and t.status != "paused":  # a paused ticket comes back to its question
                self._left_gate(t, g)
            return
        if self._still_busy(t):
            return
        stage = self.cfg.workflow.get(t.status)
        last = self.store.last_run(t.id, BUILD_ROLES)
        run = last["id"] if last else None
        mine = g if g and g.get("stage") == stage.id else None
        if mine and mine["state"] == "answered" and not mine.get("handled"):
            self._send_back(t, mine, stage)
        elif mine and mine["state"] == "approved" and mine.get("run") == run:
            self._decide("approval", "approved", f"{mine['id']}: you said OK", t.id, {"gate": mine["id"]})
            self._pass(t, "", f"{stage.id}: you said OK ({mine['id']})")
        elif mine and mine["state"] == "open" and mine.get("run") == run:
            return
        elif mine is None and (why := self._no_ok_needed(t, stage)):
            # `when` only decides about a ticket never asked about: once asked, later work needs an OK too
            self._decide("approval", "skipped", why, t.id)
            self._pass(t, "", f"{stage.id}: no OK needed, {why}")
        else:
            ok = gates.last_ok(g)
            ok = ok if ok and ok.get("stage") == stage.id else None  # the OK of another stage says nothing here
            files = self._changed_since(t, ok["head"]) if ok else None
            if mine and mine["state"] == "approved" and (why := ok_scope.kept(files)):
                self._keep_ok(t, mine, stage, run, why)
            else:
                self._ask(t, g, stage, run, ok_scope.changed_line(ok["id"], files) if ok else "")

    def _changed_since(self, t: Ticket, head: str | None) -> list[str] | None:
        """The files the ticket itself changed since commit `head`; None when koi cannot tell."""
        if not (head and t.meta.get("branch")):
            return None
        try:
            return gitops.changed_since(self.cfg.repo, head, t.meta["branch"], self._base_ref(t))
        except (gitops.GitError, OSError, ValueError) as e:  # ValueError: a file name that is not text
            self.store.event("approval_compare", f"could not compare the work with the last OK, so koi asks again: {e}", t.id)
            return None

    def _head(self, t: Ticket) -> str | None:
        """The commit a question is about; None without a (readable) branch."""
        branch = t.meta.get("branch")
        try:
            return gitops.git("rev-parse", "--verify", f"refs/heads/{branch}", cwd=self.cfg.repo) if branch else None
        except (gitops.GitError, OSError):
            return None

    def _keep_ok(self, t: Ticket, g: dict, stage: Stage, run: int | None, why: str) -> None:
        """The OK goes on to cover the ticket. `head` stays: later work is compared with what the person saw."""
        self.board.update(t.id, gate={**g, "run": run})
        why = f"your OK ({g['id']}) still holds: {why}"
        self._decide("approval", "kept", why, t.id, {"gate": g["id"], "run": run})
        self._pass(t, "", f"{stage.id}: {why}")

    def _still_busy(self, t: Ticket) -> bool:
        """An agent works on the ticket or its merge is under way: act on the decision when that is over."""
        return (t.id == self._landing or any(r["ticket_id"] == t.id for r in self.store.active_runs())
                or any(t.id == lead or t.id in c["members"] for lead, c in self._merges.items()))

    def _no_ok_needed(self, t: Ticket, stage: Stage) -> str:
        """Why this stage does not ask about the ticket (`when`), or ''."""
        if stage.when != "design" or ui_work.is_design(t, [r["role"] for r in self.store.runs(t.id)]):
            return ""
        return "it is not design work (not a uiux ticket, and its agent did not mark it as a design change)"

    def _ask(self, t: Ticket, before: dict | None, stage: Stage, run: int | None, changed: str = "") -> None:
        g = gates.new_gate(before, stage.id, stage.checklist, run, _now(), self._head(t), changed)
        log = f"waits for your OK ({g['id']})" + (f". {changed}" if changed else "")
        self.board.update(t.id, gate=g, log=log)  # first: a restart never asks twice
        why = f"{g['id']} asks for your OK in {stage.id}" + (f". {changed}" if changed else "")
        self._decide("approval", "asked", why, t.id, {"gate": g["id"], "run": run})
        self.notify(gates.question(t, g), t.id, kind="needs_human",
                    short=push_text.approval(t.id, t.title, g.get("checklist") or [], *gates.commands(t, g), changed))

    def _answer_handoff(self, t: Ticket, g: dict) -> None:
        said = "\n".join(f"> {line}" for line in str(g.get("text") or "").splitlines())
        self.board.add_handoff(t.id, "coordinator", (
            f"# {t.id} · coordinator\n## The person looked at the work and wants a change ({g['id']})\n{said}\n\n"
            "## Next step\n- Make this change; it wins over the plan and earlier handoffs. Keep the rest of the work "
            "on the branch.\n- Leave new proof (screenshots for anything visible): the person is asked again.\n"))

    def _send_back(self, t: Ticket, g: dict, stage: Stage) -> None:
        self._answer_handoff(t, g)
        self.board.update(t.id, status=stage.on_fail, attempts=0, return_to=None, gate={**g, "handled": True},
                          log=f"{stage.id}: your answer to {g['id']} goes to the agent, back to {stage.on_fail}")
        self._decide("approval", "answered", f"{g['id']}: {g.get('text')}", t.id, {"gate": g["id"]})

    def _left_gate(self, t: Ticket, g: dict) -> None:
        """The ticket was moved out of its approve stage: nothing waits any more, and no answer gets lost."""
        if g["state"] == "open":
            self.board.update(t.id, gate={**g, "state": "closed"},
                              log=f"{g['id']} closed: the ticket was moved to {t.status} without your OK")
        elif g["state"] == "answered" and not g.get("handled"):
            self._answer_handoff(t, g)
            self.board.update(t.id, gate={**g, "handled": True})

    def _queued_text(self, open_: list[Ticket]) -> str:
        """The detail of `project_state` while work is queued: says so when all of it waits for an OK."""
        gated = self.approve_stages
        if any(t.status in self.active + self.human_stages and t.status not in gated for t in open_):
            return "work queued"
        return f"{sum(t.status in gated for t in open_)} ticket(s) wait for your OK"
