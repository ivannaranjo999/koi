"""The queue snapshot of Engine: why ready tickets do not merge yet, and the store key `queue` (docs/queue.md)."""

from __future__ import annotations

import datetime as dt
import json
import time

from koi import limit_reasons, merge_queue
from koi import queue as queue_mod
from koi.workflow import END


class QueueStateMixin:
    def _check_holds(self) -> None:
        """Why each ticket with a pending full check waits: its check runs, or what keeps it from starting."""
        cap = max(1, int(self.cfg.limits.max_checks or 1))
        for t in self.board.tickets():
            raw = self.store.get(f"check:{t.id}")
            if not raw:
                continue
            if t.id in self._checks:
                self._hold("check_running", "the full check is running; the ticket moves on when it ends",
                           t.id, clears_when="when the check finishes")
            elif self._runner_gate_closed():
                self._hold("docker_gate", "Docker is not working: no full check can start", t.id,
                           clears_when="when Docker answers again")
            elif self._check_after(raw) > time.time():
                self._hold("check_retry", "its full check could not finish; koi runs it again in a moment", t.id,
                           clears_when="when the short wait after the last try is over")
            elif len(self._checks) >= cap:
                self._hold("check_slot", tid=t.id,
                           **limit_reasons.reason("check_slot", len(self._checks), cap, who=self._checks))
            elif files := self._check_blocked_by(t):
                self._hold("check_lane", f"its full check waits for {', '.join(files)}: both change the same files",
                           t.id, clears_when="when that merge or check ends", data={"waits_for": files})
            else:
                self._hold("check_waiting", "waits for the full check", t.id,  # `_merge_line` adds its number
                           clears_when="when its turn comes")

    @staticmethod
    def _check_after(raw: str) -> float:
        try:
            return float(json.loads(raw).get("after") or 0)
        except (ValueError, TypeError, AttributeError):
            return 0.0

    def _merge_holds(self) -> None:
        """Say why every ready_to_merge ticket is still not merged (blocks="merge"), and why the release waits
        (blocks="release"). Read-only: derived from the state the merge path leaves behind; decisions unchanged."""
        g = self.cfg.git
        ready = [t for t in self.board.tickets() if t.status == "ready_to_merge"]
        if ready:
            in_check = {m for c in self._merges.values() for m in c["members"]} | set(self._merges)
            slot_free = self._merge_slot_free()
            blocker = self._resolver_blocker() if self._parked_merge else None
        for t in ready:
            def hold(code, text, clears="", data=None):
                self._hold(code, text, t.id, blocks="merge", clears_when=clears, stage="ready_to_merge", data=data)
            if not t.meta.get("branch"):
                hold("no_branch", "ready to merge but it has no branch", "a person fixes the ticket")
                continue
            todo, waiting = self.ship_state(t)
            if t.id in in_check:
                hold("merge_check", "its merge is prepared and being verified in the background",
                     "the verify command ends")
            elif self._landing and str(self._landing) == t.id:
                hold("merge_lane", "landing on the base branch right now", "the push is done")
            elif t.id in self._parked_merge:
                hold("parked_resolver", "its merge conflicts and waits for the conflict resolver"
                     + (f" ({blocker})" if blocker else ""), blocker or "the resolver starts",
                     {"why": self._parked_merge[t.id].get("why")})
            elif waiting:
                hold("ships_with", "ships together with " + ", ".join(waiting) + ", which are not ready yet",
                     "all partners are ready_to_merge", {"partners": waiting})
            elif not g.auto_merge:
                hold("auto_merge_off", "git.auto_merge is off: needs you to merge it", "you merge the branch")
            elif self._runner_gate_closed():
                hold("docker_gate", "Docker is not working: no merge can start", "Docker works again")
            elif t.id in self._lane_held and (checking := self._merge_blocked_by(todo or [t])):
                hold("merge_lane", f"waits for the full check of {', '.join(checking)}: both change the same files",
                     "when that check ends", {"checks": checking})
            elif self._landing:
                hold("merge_lane", f"one lane: {self._landing} is landing", f"{self._landing} has landed",
                     {"waits_for": [str(self._landing)]})
            elif self._merges and not slot_free and len(self._merges) >= max(1, self.cfg.limits.max_background):
                r = limit_reasons.reason("merge_slots", len(self._merges), max(1, self.cfg.limits.max_background),
                                         who=self._merges)
                hold("merge_slots", r["text"], r["clears_when"], r["data"])
            elif self._merges and not slot_free:
                hold("merge_load", f"{', '.join(sorted(self._merges))} already merging and the machine is overloaded",
                     "when a merge in flight ends or the load drops")
            elif self._merges:
                hold("merge_lane", f"one lane: {', '.join(sorted(self._merges))} merging", "that merge ends",
                     {"waits_for": sorted(self._merges)})
            else:
                hold("merge_retry", "its merge did not finish; koi tries again next tick", "the next attempt")
        try:
            if not self._unreleased_ids():
                return
            if (ids := self._merges_in_flight()):
                self._hold("release_merge_in_flight", f"waits for the merge in flight ({', '.join(ids)})",
                           blocks="release", clears_when="the merge ends")
            if self.store.get("release_failed_msg") and self.store.get("release_failed_at"):
                self._hold("release_failed", "the last release attempt failed: " + str(
                    self.store.get("release_failed_msg"))[:200], blocks="release", clears_when="the next retry")
            last = self._last_release_decision()
            if last and last["action"] != "release":
                self._hold("release_wait", str(last["reason"]), blocks="release",
                           data={"action": last["action"], "blocked": bool(last.get("blocked"))})
            elif last and g.release != "auto":
                self._hold("release_wait", "git.release is manual: " + str(last["reason"]), blocks="release",
                           clears_when="you run koi release")
        except Exception:
            pass

    def _merge_line(self, tickets: list) -> list[dict]:
        """The merge queue for display: every ready merge and pending full check, in order, with its recorded reason.
        No git merge is tried here, so only a merge that is already parked counts as conflicted."""
        merging = {m for c in self._merges.values() for m in c["members"]} | set(self._merges)
        items, unnumbered = [], {}
        for t in tickets:
            ready = t.status == "ready_to_merge"
            if not ready and not (t.status == "testing" and self.store.get(f"check:{t.id}")):
                continue
            stage = merge_queue.stage(t.id, ready, self._landing, merging, self._checks)
            r = next((r for r in self.reasons.all() if t.id in r.tickets and (r.blocks == "merge") == ready), None)
            blocked = []
            if stage == "waiting_check":  # also while the reason is another one, e.g. no free slot
                blocked = self._check_blocked_by(t)
            elif stage == "waiting_merge" and r:
                blocked = merge_queue.blocked_by(r.data)
            if r and r.code == "check_waiting":
                unnumbered[t.id] = r
            items.append({"id": t.id, "title": t.title, "stage": stage, "text": r.text if r else "",
                          "blocked_by": blocked,
                          "rank": merge_queue.merge_rank(t, self._hotfix_lane(t), ready and t.id in self._parked_merge,
                                                         ready and self._resolver_budget_spent(t.id))})
        line = merge_queue.build(items)
        for e in line:
            if (r := unnumbered.get(e["id"])):
                e["text"] = r.text = merge_queue.waiting_text(e["pos"])
        return line

    def save_queue_snapshot(self) -> None:
        """Build the queue snapshot (rank + reasons per ticket) and keep it under store key `queue`.
        Plain code; an error logs one `queue_error` event and never stops the tick."""
        try:
            self._merge_holds()
            tickets = self.board.tickets()
            runs = [{"ticket_id": r["ticket_id"], "role": r["role"], "since": r["started_at"],
                     "model": "no AI" if self.is_command_role(r["role"]) else r["model"]}
                    for r in self.store.active_runs()]
            for t in tickets:  # a full check runs in the background pool: no AI, no run row
                if t.id in self._checks and all(x["ticket_id"] != t.id for x in runs):
                    runs.append({"ticket_id": t.id, "role": "check", "since": None, "model": "no AI"})
            line = self._merge_line(tickets)  # before the snapshot: it numbers the `check_waiting` reasons
            until = None
            try:
                until = self.paused_until()
            except ValueError:
                pass
            now = dt.datetime.now(dt.timezone.utc).isoformat()
            snap = queue_mod.snapshot(
                tickets, runs, self.reasons, self.ranked, now,
                {"agents_max": self.cfg.billing.max_parallel, "started": self.started_tick,
                 "changes_at": until.isoformat() if until and until > dt.datetime.now(dt.timezone.utc) else None,
                 "statuses": [s.id for s in self.cfg.workflow.stages if s.id != END],
                 "active": self.active})
            snap["merge_queue"] = line
            self.store.set("queue", json.dumps(snap))
        except Exception as e:
            self.store.event("queue_error", f"{type(e).__name__}: {e}")
