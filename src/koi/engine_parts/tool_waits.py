"""Tickets that cannot go on without a project tool: recorded at the end of a run, held, and sent back by themselves."""
from __future__ import annotations

from koi import quiet_events, sent_back, tool_approval, tool_requests
from koi.board import Ticket


class ToolWaitsMixin:
    def _record_tool_requests(self, tid: str, role: str, result: dict) -> list[str]:
        """Keep the run's `tool_requests`; the log says what became of one koi did not keep. Returns the names of the tools
        the ticket has to wait for. Never fails the run."""
        raw, wait = result.get("tool_requests"), []
        for item in raw[:tool_requests.MAX_PER_RUN] if isinstance(raw, list) else []:
            try:
                if name := self._tool_request(tid, role, item):
                    wait.append(name)
            except ValueError as e:
                self.board.update(tid, log=f"{role}: tool request not used: {e}")
            except Exception as e:
                self.store.event("tool_request_error", f"could not record a tool request: {type(e).__name__}: {e}", tid)
        return list(dict.fromkeys(wait))

    def _tool_request(self, tid: str, role: str, item) -> str:
        """The name when the ticket waits for it, else "". ValueError: the agent does not get it this way."""
        new = tool_requests.normalize(item)
        name = new["tool"].name
        if name in {t.name for t in self.cfg.project_tools}:  # a person's own declaration is never changed by an agent
            stands = tool_approval.standing(self.cfg, self.store, name)
            if stands != "open":
                raise ValueError(f"the project tool {name} is " + (
                    "there already" if stands == "there" else "declared, but a person decided not to build it"))
        else:
            request, is_new = tool_requests.add(self.store, tid, role, new)
            self.store.event("tool_request", f"{role} asks for the project tool {name}", tid)
            row = tool_approval.row_for(self.cfg, self.store, [name])
            if is_new and row and not new["blocking"]:  # a held ticket tells it itself
                self.notify(f"{tid}: {row['what']}: {request['why']}\n→ koi describe todo {tool_approval.TICKET} {row['id']}",
                            tid, kind="human_action")
        return name if new["blocking"] else ""

    def _hold_for_tools(self, t: Ticket, role: str, result: dict, names: list[str]) -> bool:
        """Hold the ticket when its run cannot go on without `names`. It costs no attempt. A question only a person can
        answer comes first: the answer sends the ticket on. Other questions are kept for the next run, as in a re-plan."""
        if not names or (result.get("status") == "needs_human" and result.get("human_only")):
            return False
        if asked := tool_requests.questions(result):
            self.board.add_handoff(t.id, "coordinator", tool_requests.questions_note(t.id, role, asked))
        self.board.update(t.id, **{tool_requests.WAITS: names})
        self._needs_human(t, f"{role} {tool_requests.hold_reason(names, asked)}")
        return True

    def tool_waits_tick(self) -> None:
        """Every tick: a held ticket goes back to its stage when each tool it waits for is there or will not come. What a
        tool's state is comes only from `tool_approval.standing`, so a ticket can wait only for something that is listed in
        Needs you or being built."""
        try:
            tool_requests.forget_declared(self.cfg, self.store)
            held = [t for t in self.board.tickets() if t.meta.get(tool_requests.WAITS)]
        except Exception as e:
            return self._tool_wait_error(e)
        for t in held:
            try:
                self._tool_wait(t)
            except Exception as e:  # one damaged ticket must not stop the others
                self._tool_wait_error(e, t.id)

    def _tool_wait_error(self, e: Exception, tid: str = "") -> None:
        text = f"tickets that wait for project tools: {type(e).__name__}: {e}"
        quiet_events.event(self.store, "tool_request_error", text, text, tid or None, slot=tid)

    def _tool_wait(self, t: Ticket) -> None:
        names = tool_requests.waits(t)
        if t.status == "paused":  # resumed, it waits again
            return
        if not names:  # a person moved it on
            self.board.update(t.id, **{tool_requests.WAITS: None})
            return
        stands = {n: tool_approval.standing(self.cfg, self.store, n) for n in names}
        if "open" not in stands.values():
            self._tools_decided(t, [n for n in names if stands[n] == "there"], [n for n in names if stands[n] == "no"])

    def _tools_decided(self, t: Ticket, there: list[str], without: list[str]) -> None:
        target = t.meta.get("return_to")
        target = target if target in self.active else "planned"
        self.board.add_handoff(t.id, "coordinator", tool_requests.back_note(t.id, there, without))
        said = "; ".join(filter(None, (f"has {', '.join(there)}" if there else "",
                                       f"goes on without {', '.join(without)}" if without else "")))
        self.board.update(t.id, status=target, return_to=None, **{tool_requests.WAITS: None},
                          **sent_back.mark(t, target, sent_back.TOOLS, self.cfg.workflow), log=f"project tools: {said}")
        self.store.event("tool_wait_over", f"project tools: {said}", t.id)
