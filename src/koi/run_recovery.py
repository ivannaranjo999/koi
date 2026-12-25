"""Goes on with a run on which koi was killed while it started or finished it (T-517). No AI, no engine import.

Starting: the run row exists before the agent does, and its `handle` is saved last. A running row without a handle was
cut in between: `end_cut_start` ends it and the stage starts again.

Finishing: `Finishing` is the store's note of a run whose result is being processed (`run_finishing:<run id>`): how the
ticket stood before, and the steps already done. It is forgotten when the processing ended. After a kill, `go_on`
processes the run again from its `out/` folder, unless the ticket moved on, and nothing is done twice."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from koi import executors
from koi.board import HUMAN_STATUS, Board, BrokenTicketError, Ticket
from koi.executors import Usage
from koi.store import utcnow

KEY = "run_finishing:"
_SAME = ("status", HUMAN_STATUS, "role", "then_roles", "attempts", "bounces", "docs_bounces", "conflicts", "replans")
_GROWS = ("continuations", "infra_failures")  # koi resets them before it decides, so only more of them is a decision


def flow(t: Ticket) -> dict[str, Any]:
    """The fields of a ticket that change when a run's result was acted on, or when a person took the ticket."""
    return {k: t.meta.get(k) or None for k in _SAME} | {k: int(t.meta.get(k) or 0) for k in _GROWS}


def moved_on(before: dict, now: dict) -> bool:
    """Did the ticket go on (by koi or a person) since `before`? Then the run's result must not be used again."""
    return any(before.get(k) != now[k] for k in _SAME) or any(now[k] > int(before.get(k) or 0) for k in _GROWS)


def usage_fields(stats: Usage) -> dict[str, Any]:
    """What a run used, as columns of its row."""
    return {"cost_usd": stats.cost_usd, "input_tokens": stats.input_tokens, "output_tokens": stats.output_tokens,
            "cache_read_tokens": stats.cache_read_tokens, "num_turns": stats.num_turns, "session_id": stats.session_id}


class Finishing:
    """The run being finished now. `again`: koi was killed during an earlier try, whose note this is."""

    def __init__(self, store, board: Board, run, t: Ticket, how: dict[str, bool]):
        self.store, self.board, self.tid, self.key = store, board, t.id, f"{KEY}{run['id']}"
        saved = store.get(self.key)
        self.again = saved is not None
        self.data: dict[str, Any] = json.loads(saved) if saved else {
            "flow": flow(t), "how": how, "steps": {}, "handoffs": [h.name for h in board.handoffs(t.id)],
            "children": [c.id for c in board.children(t.id)]}
        if not self.again:
            self._save()

    def _save(self) -> None:
        self.store.set(self.key, json.dumps(self.data))

    def once(self, step: str, do: Callable[[], Any]) -> Any:
        """Do a step whose repetition would double something or give another answer, unless an earlier try finished
        it. Returns what the step returned (kept as JSON)."""
        if step not in self.data["steps"]:
            self.data["steps"][step] = do()
            self._save()
        return self.data["steps"][step]

    def expect(self, count: dict[str, Any]) -> None:
        """koi wrote these fields itself but has not moved the ticket on yet: they are no reason to drop the run. Only
        these: a person may have changed others."""
        self.data["flow"].update({k: v or None for k, v in count.items() if k in _SAME})
        self._save()

    def handoff(self, tid: str, role: str, text: str) -> Path | None:
        """The same handoff, when an earlier try already wrote it (`Board.handoff_twin`)."""
        if not self.again or tid != self.tid:
            return None
        return next((h for h in self.board.handoffs(tid) if h.name not in self.data["handoffs"]
                     and h.stem.partition("-")[2] == role and h.read_text(errors="replace") == text), None)

    def child(self, parent: str, title: str) -> Ticket | None:
        """The part of a split that an earlier try already filed under this title. Each is given out once."""
        if not self.again or parent != self.tid:
            return None
        found = next((c for c in self.board.children(parent)
                      if c.id not in self.data["children"] and c.title == title), None)
        if found:
            self.data["children"].append(found.id)
        return found


def forget(store, run_id: int) -> None:
    store.set(f"{KEY}{run_id}", None)


def _unfinished(e, run, data: dict) -> bool:
    """Must this ended run be processed again? An interrupted one not: its stage starts again anyway."""
    if run is None or run["status"] == "interrupted" or not (Path(run["workdir"] or "") / "out").is_dir():
        return False
    try:
        t = e.board.get(run["ticket_id"])
    except (KeyError, BrokenTicketError):
        return False
    if e.store.runs(t.id, limit=1)[0]["id"] != run["id"]:
        return False  # the stage already ran again
    if run["role"] == "resolver" and not e.resolver_waits_for(run):
        return False
    return not moved_on(data["flow"], flow(t))


def go_on(e) -> None:
    """At the first tick, before the copies of ended runs are deleted: finish what koi was killed on."""
    for key, raw in e.store.state_prefix(KEY).items():
        try:
            data, run = json.loads(raw), e.store.run(int(key.removeprefix(KEY)))
            if run is not None and run["status"] == "running":
                continue  # `check_runs` finishes it and finds the note
            again = _unfinished(e, run, data)
        except (ValueError, TypeError, KeyError, AttributeError):  # a damaged note must not stop the others
            again = False
        if not again:
            e.store.set(key, None)
            continue
        e.store.event("run_recovered", f"{run['role']} run {run['id']}: koi was stopped while it processed the result; "
                      "it goes on with it", run["ticket_id"])
        e.finish_run(run, **data["how"])
        e._integrate_pending(run["ticket_id"])


def finished_event(e, run, outcome: str, stats: Usage) -> None:
    """The one event of a run that came to its own end, with any outcome. `views.events` reads its words."""
    e._once("event", lambda: e.store.event(
        "run_finished", f"{run['role']} run {run['id']}: {outcome} (${stats.cost_usd:.2f})", run["ticket_id"]))


def end_interrupted(e, run, outcome: str, what: str, then: str = "", **fields: Any) -> None:
    """The one ending of a run that was cut off or stopped, not failed: its row, the ticket's log, the event and the
    notice. `what` happened, as the rest of a sentence about the run; `then`: one more sentence for the notice."""
    tid, role, text = run["ticket_id"], run["role"], f"run {run['id']} {what}"
    e.store.update_run(run["id"], status="interrupted", outcome=outcome, **fields)
    try:
        e.board.update(tid, log=f"{role}: {text}")
    except (KeyError, BrokenTicketError):  # deleted or broken by hand: the run has ended all the same
        pass
    e.store.event("run_interrupted", f"{role} {text}", tid)
    e.notify(f"{tid}: {role} {text}.{then and ' ' + then}", tid, kind="interrupted", push=False)


def end_cut_start(e, run) -> bool:
    """End a run that was cut while it started: no attempt, no question, the stage starts again. An agent whose
    handle was not saved is stopped first. False: Docker did not say whether there is one; asked again next tick."""
    tid, role = run["ticket_id"], run["role"]
    try:
        getattr(e.runner, "remove_run", lambda run_id: None)(run["id"])
    except Exception as err:  # noqa: BLE001  two agents must never work on one ticket: wait
        if run["id"] not in e.unsure_starts:
            e.unsure_starts.add(run["id"])
            e.notify(f"{tid}: {role} run {run['id']} was cut off while it started, and koi cannot tell whether its "
                     f"agent still works ({err}). The ticket waits until Docker answers.", tid, kind="error")
        return False
    fields: dict[str, Any] = {}
    if run["workdir"]:
        try:  # the agent may have worked, even to its end, while koi was down
            fields = usage_fields(executors.get(run["tool"]).parse_usage(Path(run["workdir"])) or Usage())
        except Exception as err:  # noqa: BLE001
            e.store.event("executor_error", f"could not read the usage of run {run['id']}: {err}", tid)
    if role == "resolver":
        e.uncount_resolver(run)
    end_interrupted(e, run, "host_restart", "was cut off while it started (koi or the machine stopped)",
                    ended_at=utcnow(), **fields)
    e._cleanup(run)
    return True
