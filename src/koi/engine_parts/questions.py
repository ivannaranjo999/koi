"""Planner questions in the engine (T-407): store them, hold only the ticket that must wait, act on answers.

The rules and wording live in `koi.questions` (pure); `koi.answers` records what the human says. Here only the
ticket status follows from them.
"""

from __future__ import annotations

from typing import Any

from koi import questions
from koi.board import Ticket

SKIP_STATUSES = ("paused", "dropped")  # the human stopped these: an answer never restarts them


def _with_kind(raw: Any, needs_human: bool) -> Any:
    """A question of a planner that stopped (`needs_human`) waits unless it says `go`: a forgotten `kind` must not
    turn "I need a person" into "go on"."""
    if not needs_human:
        return raw
    return [{**q, "kind": "wait"} if isinstance(q, dict) and str(q.get("kind")).strip().lower() not in questions.KINDS
            else q for q in (raw if isinstance(raw, list) else [raw])]


def _merged_questions(before: list[dict], new: list[dict]) -> list[dict]:
    """Answered questions stay and are not asked again; open ones are replaced by `new`. A question asked again keeps
    its id, date and `notified` flag; others get a fresh id, so an id never changes its meaning."""
    kept = [q for q in before if q.get("status") == "answered"]
    known = {str(q.get("text")).casefold(): q for q in before}
    last = max((int(n) for q in before if (n := str(q["id"])[1:]).isdigit()), default=0)
    out = list(kept)
    for q in new:
        old = known.get(q["text"].casefold())
        if old is None:
            last += 1
            out.append({**q, "id": f"Q{last}"})
        elif old.get("status") != "answered":
            out.append({**q, "id": old["id"], "asked": old.get("asked") or q["asked"],
                        **({"notified": True} if old.get("notified") else {})})
    return out


def _new_answers(t: Ticket) -> list[dict]:
    return [q for q in questions.questions(t) if q.get("status") == "answered" and not q.get("handled")]


def _said(q: dict) -> str:
    return f"{q['id']}: {q.get('text')} -> {q.get('answer') or '(no answer)'}"


class QuestionsMixin:
    def _planner_questions(self, t: Ticket, result: dict) -> bool:
        """Store a planner run's questions, assumptions and self-interview on the ticket.
        True: the outcome is dealt with (the ticket waits for the human, or goes on with the defaults)."""
        t = self.board.get(t.id)  # an answer may have come in while the run was being processed
        needs_human = result.get("status") == "needs_human"
        new = questions.normalize(_with_kind(result.get("questions"), needs_human), mode=self.cfg.planner.questions)
        before = questions.questions(t)
        qs = _merged_questions(before, new)
        wait = [q for q in qs if q.get("kind") == "wait" and q.get("status") != "answered"]
        push = self._once("push", lambda: any(not q.get("notified") for q in wait))  # the next lines reset it
        for q in wait:
            q["notified"] = True
        if qs != before:
            self.board.update(t.id, questions=qs)
        written = self._write_plan_sections(t, {
            "Assumptions": questions.assumptions_md(qs, result.get("assumptions")),
            "Decisions": questions.interview_md(questions.normalize_interview(result.get("interview")))})
        choice = "wait" if wait else "go" if new else "none"
        self._once("questions", lambda: self._decide(
            "questions", choice, "; ".join(q["text"] for q in new) or "the planner asked nothing", t.id,
            {"asked": len(new), "waited": len(wait), "sections": written}))
        if wait:
            # koi.needs reads the questions out of this reason: keep its form
            self._needs_human(self.board.get(t.id), "planner has questions: " + "; ".join(q["text"] for q in wait),
                              push=push, how=f'koi retry {t.id} --note "your answer" (the planner reads it and '
                                             "plans again; without a note it asks again)")
            return True
        if needs_human and new:
            self._replan(self.board.get(t.id), "the planner stopped, but none of its questions has to wait for the "
                         "human: go on with the proposed defaults, which are recorded as assumptions",
                         judge=self.cfg.planner.questions != "never_wait")  # there the setting overruled it
            return True
        return False

    def _write_plan_sections(self, t: Ticket, sections: dict[str, str]) -> list[str]:
        """Replace the ticket's plan sections with this run's text; the headings written. A run that gives nothing
        for a section empties what an earlier planner run wrote there, and leaves one a human wrote alone."""
        ours = {h for d in self.store.decisions(t.id, limit=1000) if d["kind"] == "questions"
                for h in d["data"].get("sections") or []}
        texts = {h: text or ("None." if h in ours else "") for h, text in sections.items()}
        body = t.body
        for heading, text in texts.items():
            body = questions.set_section(body, heading, text)
        if body != t.body:
            self.board.set_body(t.id, body)
        return [h for h, text in texts.items() if text]

    def _process_answers(self) -> None:
        """Every tick: act once on each new answer. One bad ticket never stops the others; its error is recorded
        once, not at every tick."""
        failed = self.__dict__.setdefault("_answer_errors", {})  # ticket id -> last error
        for t in self.board.tickets():
            if not t.meta.get("questions") or t.status in SKIP_STATUSES:
                continue
            try:
                new = _new_answers(t)
                if new and not self._answer_must_wait(t):
                    self._apply_answers(t, new)
                    failed.pop(t.id, None)
            except Exception as e:  # noqa: BLE001
                error = f"could not act on the answers: {type(e).__name__}: {e}"
                if failed.get(t.id) != error:
                    failed[t.id] = error
                    self.store.event("answers_error", error, t.id)

    def _answer_must_wait(self, t: Ticket) -> bool:
        """An agent works on the ticket or its merge is under way: act on the answer when that is over."""
        return (t.id == self._landing or any(r["ticket_id"] == t.id for r in self.store.active_runs())
                or any(t.id == lead or t.id in c["members"] for lead, c in self._merges.items()))

    def _apply_answers(self, t: Ticket, new: list[dict]) -> None:
        # merged but held by a blocking human action = needs_human with return_to done
        landed = t.status in ("done", "split") or (t.status == "needs_human" and t.meta.get("return_to") == "done")
        if t.status == "needs_human" and not landed:
            if questions.waiting(t):
                return  # one round: the planner gets all answers together
            # held for another reason (an agent's own question, a failure): only the human ends that wait, so a
            # `go` answer stays unhandled until the ticket has left needs_human
            if any(q.get("kind") == "wait" for q in new):
                self._answers_to_planner(t, new, "the human answered your questions")
            return
        changed = [q for q in new if q.get("differs")]
        if not changed:
            self._answers_handled(t, new, "; ".join(f"{q['id']} confirmed" for q in new))
        elif landed:
            for q in changed:
                self._answer_follow_up(t, q)
            self._answers_handled(t, [q for q in new if not q.get("differs")])
        else:
            self._answers_to_planner(t, new, "the human answered " + ", ".join(q["id"] for q in changed)
                                     + " differently from the default")

    def _answers_handled(self, t: Ticket, done: list[dict], log: str | None = None, **changes: Any) -> None:
        """Mark `done` as acted on, together with the change they cause (one write)."""
        if not done:
            return
        ids = {q["id"] for q in done}
        qs = [{**q, "handled": True} if q["id"] in ids else q for q in questions.questions(self.board.get(t.id))]
        self.board.update(t.id, log=log, questions=qs, **changes)

    def _answers_to_planner(self, t: Ticket, new: list[dict], why: str) -> None:
        """Back to the Ideas stage with the answers. Not `_replan`: the human changed something, nobody failed, so
        no run is judged, no model floor is set and the re-plan limit is not used up."""
        lines = [f"- {_said(q)}" + (f" (your default was: {q['default']})" if q.get("default") else "") for q in new]
        self.board.add_handoff(t.id, "coordinator", (
            f"# {t.id} · coordinator\n## Answers from the human\n" + "\n".join(lines) + "\n\n"
            "## Next step\n- Plan with these answers; they win over earlier assumptions and plans. Do not ask them "
            "again.\n- Work already on the branch is kept; say what to keep, change or undo.\n"))
        self._answers_handled(t, new, f"back to planning: {why}", status="backlog", return_to=None, attempts=0,
                              bounces=0, docs_bounces=0, conflicts=0, continuations=0, stalled=0, infra_failures=0)
        self._decide("answer", "replan", why, t.id, {"answers": [q["id"] for q in new]})

    def _answer_follow_up(self, t: Ticket, q: dict) -> None:
        """The work has landed on the default: a new ticket makes the difference."""
        body = (f"## Goal\n{t.id} (“{t.title}”) was finished on an assumption, and the human has now answered "
                f"differently. Change the result to match the answer.\n\n- Question: {q.get('text')}\n"
                f"- Assumed: {q.get('default') or '(no default)'}\n- Answer: {q.get('answer')}\n\n"
                "## Acceptance criteria\n- [ ] The product behaves as the answer says, and tests and docs match it.\n")
        by = {"requested_by": t.requested_by} if t.requested_by else {}
        # always a feature: a bug that names a merged ticket would count as damage done by it
        nt = self.board.create(f"Follow up {t.id}: {q.get('text')}"[:120], body, priority=t.priority, depends_on=[], **by)
        self._answers_handled(t, [q], f"{q['id']} answered differently after the work landed: follow-up {nt.id}")
        self.board.update(nt.id, log=f"follow-up of {t.id}: {q['id']} was answered differently")
        self._decide("answer", "follow_up", f"{_said(q)}: {nt.id}", t.id, {"ticket": nt.id})
