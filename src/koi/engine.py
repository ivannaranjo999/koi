"""The coordinator engine: plain code, no tokens.

Every tick: collect finished runs, sync with the remote now and then, start new runs if the
budget allows, release when due (`git.release: auto`). All ticket status changes happen here.
"""

from __future__ import annotations

import datetime as dt
import json
import shutil
import threading
import time
from contextlib import contextmanager
from dataclasses import fields as dc_fields

from koi import times
from koi import budget as budget_mod
from koi.background import BackgroundPool
from koi import gitops, ops, routines, runner_health
from koi import queue as queue_mod
from koi import runners as runners_mod
from koi.board import Board, Ticket
from koi import config as config_mod
from koi.config import TIERS, Config, RoleConfig
from koi.notify import Notifier
from koi.store import Store
from koi.workflow import END, Stage, default_workflow
from koi.telegram import TelegramBot, UrllibTransport, describe_error
from koi.engine_parts.common import (  # noqa: F401  re-exports
    ACTIVE_STATUSES, CODING_ROLES, DIGEST_EVERY_H, DIGEST_HOUR, HOLDING_STATUSES, IDLE_STATES,
    INFRA_OUTCOMES, INTEGRATE_STATUSES, LIMIT_TEXT, MAX_CONTINUATIONS, MAX_HOST_RESTARTS,
    MAX_INFRA_FAILURES, RESOLVER_TRIES, RISKS, StreamStats, USAGE_WARN_AFTER, _brain_areas, _child_priority,
    _coding_complexity, _coding_roles, _norm_path, _now, _pr_body, _tail, active_statuses, holding_statuses,
    integrate_statuses, parse_stream, read_result, role_for, touches_overlap,
)
from koi.engine_parts.housekeeping import HousekeepingMixin
from koi.engine_parts.hotfix import HotfixMixin
from koi.engine_parts.idle import IdleMixin
from koi.engine_parts.integrate import IntegrateMixin
from koi.engine_parts.merge import MergeMixin
from koi.engine_parts.merge_complete import MergeCompleteMixin
from koi.engine_parts.release_auto import AutoReleaseMixin
from koi.engine_parts.releasing import ReleaseMixin
from koi.engine_parts.resolver import ResolverMixin
from koi.engine_parts.shipping import ShippingMixin
from koi.engine_parts.run_start import RunStartMixin
from koi.engine_parts.runs import RunsMixin
from koi.engine_parts.outcomes import OutcomesMixin
from koi.engine_parts.checks import ChecksMixin
from koi.engine_parts.verdicts import VerdictsMixin
from koi.engine_parts.schedule import ScheduleMixin
from koi.engine_parts.models import ModelsMixin
from koi.engine_parts.gate import GateMixin
from koi.engine_parts.mcp_gate import McpGateMixin


class Engine(IdleMixin, HousekeepingMixin, IntegrateMixin, ReleaseMixin, AutoReleaseMixin, ResolverMixin,
             ShippingMixin, HotfixMixin, MergeMixin, MergeCompleteMixin, RunStartMixin, RunsMixin, OutcomesMixin,
             ChecksMixin, VerdictsMixin, ScheduleMixin, ModelsMixin, GateMixin, McpGateMixin):
    def __init__(self, cfg: Config, runner=None, budget=None, notifier=None, store: Store | None = None,
                 bot=None):
        self.cfg = cfg
        self.global_free: Callable[[], float] | None = None  # set by the Supervisor: slots left across projects
        # set by the Supervisor on engines sharing its subscription budget: agents running across all projects
        self.running_total: Callable[[], int] | None = None
        self.file_capped = 0  # tickets the same-file cap held at the last candidates() (T-299)
        self.store = store or Store(cfg.db_path)
        self.board = Board.for_config(cfg)
        self.board.ensure()
        self.runner = runner or runners_mod.make(cfg)
        self.budget = budget or budget_mod.make(cfg, self.store)
        self._tool_gate_reason: dict[str, str] = {}
        self.notify = notifier or Notifier(self.store, cfg.telegram.chat_ids)
        self.stop_event = threading.Event()
        self.background = BackgroundPool(cfg.limits.max_background)
        self._sweep_jobs: dict[str, tuple[str, str, str]] = {}  # sweep:<branch> -> (sha, command, branch)
        token = self.cfg.secret("TELEGRAM_BOT_TOKEN")
        if bot is None and token and cfg.telegram.chat_ids:
            bot = TelegramBot(self, cfg.telegram.chat_ids, UrllibTransport(token))
        self.bot = bot
        self._last_remote_sync = dt.datetime.min.replace(tzinfo=dt.timezone.utc)
        self._last_gate_reason: str | None = None
        self._timing_warned: dict[str, bool] = {}  # warning kind -> currently flagged
        self._usage_warned = False  # the "can't read your usage" warning is out and not yet resolved
        self._work_branch_checked = False
        self._floors_checked = False
        self.release_model_fn = None  # (prompt, model) -> text; None = `claude -p` (tests inject a fake)
        self._cfg_mtime = self._cfg_stamp()  # koi.yaml mtime_ns last loaded (or last reported as broken)
        self._checks: set[str] = set()  # tickets whose full check runs in the background pool (memory only)
        self._parked_merge: dict[str, dict] = {}  # ready tickets waiting for the conflict resolver (memory only)
        # prepared merges by ticket id (the lead of a ships_with group): ws, base sha, verify in the background
        # (memory only: after a restart ready tickets simply prepare again)
        self._merges: dict[str, dict] = {}
        self._kept_resolution: set[str] = set()  # ticket ids whose resolved merge survived a moved base
        self._landing: str | None = None  # ticket whose merge is being pushed right now (memory only, for the dashboard)
        self._prep_base: dict[str, str | None] = {}  # ticket id -> base sha its merge workspace started from
        self._refreshing: dict[str, dict] = {}  # ticket id -> branch refresh running in the background
        self.issue_provider = None  # tests inject a provider; None = built from issues.* and the git remote
        self.mirror = None  # koi.issues.mirror.Mirror once built (issues.mode: mirror)
        self._mirror_off = False  # building the mirror failed: stay off until issues.mode changes
        self.board.observer = self._board_changed
        self._startup_refreshed = False  # the first sync_remote after start refreshes the in-flight branches
        for stale in (list(cfg.runs_dir.glob("merge-*")) + list(cfg.runs_dir.glob("integrate-*"))
                      if cfg.runs_dir.is_dir() else []):
            shutil.rmtree(stale, ignore_errors=True)  # a merge or refresh cut short by a restart is redone
        self._solo_sup = None
        self.reasons = queue_mod.TickReasons()  # why tickets do not start this tick (T-329)
        self.ranked: list[dict] = []  # candidates in scheduler order with their named sort key
        self.started_tick: list[str] = []
        self.busy: str | None = None  # what a long blocking step is doing (the supervisor heartbeat shows it)
        self.self_updated = False  # set after koi merged a change to its own code (supervisor restarts)

    # ------------------------------------------------------------------ loop
    def _poll_bot(self) -> None:
        if not self.bot:
            return
        try:
            self.bot.poll()
        except Exception as e:  # commands must never stop the coordinator
            self.store.event("telegram_error", describe_error(e))

    @contextmanager
    def _busy(self, what: str):
        prev, self.busy = self.busy, what
        try:
            yield
        finally:
            self.busy = prev

    def ensure_work_branch(self) -> None:
        """Once per process (first tick): create the work branch if it is missing."""
        if self._work_branch_checked:
            return
        self._work_branch_checked = True
        g = self.cfg.git
        remote = g.remote if gitops.has_remote(self.cfg.repo, g.remote) else None
        try:
            gitops.ensure_work_branch(self.cfg.repo, remote, g.work_branch, g.release_branch)
        except gitops.GitError as e:
            self.notify(f"could not prepare work branch {g.work_branch}: {e}", kind="error")

    def drop_infra_floors(self) -> None:
        """Once per process: drop kept tier floors that came only from infrastructure failures (T-335)."""
        if self._floors_checked:
            return
        self._floors_checked = True
        try:
            for t in self.board.tickets():
                if t.status == "done":
                    continue
                floors = t.meta.get("min_tiers")
                roles = set(floors) if isinstance(floors, dict) else set()
                if t.meta.get("min_tier") in TIERS and t.role:
                    roles.add(t.role)
                if not roles:
                    continue
                runs = self.store.runs(t.id, limit=500)
                for role in sorted(roles):
                    mine = [r for r in runs if r["role"] == role]
                    failed = [r for r in mine if r["status"] == "failed"]
                    # A finished run (e.g. a bounced one: success, quality 0) or a non-infra failure may be the
                    # floor's real origin; look at outcome/status, not quality (old start failures were judged 0).
                    if (not failed or any(r["outcome"] not in INFRA_OUTCOMES for r in failed)
                            or any(r["status"] == "finished" for r in mine)):
                        continue  # unknown or real origin: keep it
                    cur = self.board.get(t.id)
                    kept = dict(cur.meta.get("min_tiers") or {})
                    tier = kept.pop(role, None)
                    fields: dict = {"min_tiers": kept}
                    if role == cur.role and cur.meta.get("min_tier"):
                        tier = tier or cur.meta.get("min_tier")
                        fields["min_tier"] = ""
                    if not tier:
                        continue
                    msg = f"dropped the {tier} floor of {role}: it came only from infrastructure failures"
                    self.board.update(t.id, log=msg, **fields)
                    self.store.event("floor_dropped", msg, t.id)
                    self._decide("model", "floor_dropped", msg, t.id, {"role": role})
        except Exception as e:
            self.store.event("floor_cleanup_error", describe_error(e))

    def _cfg_stamp(self) -> int | None:
        try:
            return self.cfg.config_path.stat().st_mtime_ns
        except OSError:
            return None

    def _image_browser(self) -> bool | None:
        """Does the docker agent image have koi-shot? None for other runners or when it cannot be told
        (no image, no docker, inspect failed): then the prompt says nothing about koi-shot."""
        if self.runner.kind != "docker":
            return None
        try:
            from koi import lifecycle
            st = lifecycle.image_state(self.cfg.runner.image)
            if not st.get("exists"):
                return None
            return bool(st.get("browser"))
        except Exception:
            return None

    # Fixed while koi runs: identity, paths and secrets (the runner kind is kept too, see reload_config).
    _CFG_KEEP = ("name", "repo", "dir", "state_dir", "secrets")

    def reload_config(self) -> bool:
        """Re-read the project yaml when its mtime changed; keep the old config (and say so once) if it is broken.

        The Config object is updated in place so the budget, runner and bot, which share it, see the new values.
        """
        stamp = self._cfg_stamp()
        if stamp is None or stamp == self._cfg_mtime:
            return False
        self._cfg_mtime = stamp  # one attempt per mtime: a broken file is reported once, not every tick
        try:
            new = config_mod.load(self.cfg.name, with_secrets=False)
        except Exception as e:
            self.notify(f"{self.cfg.name}: koi.yaml changed but is invalid ({describe_error(e)}); "
                        "keeping the previous settings", kind="error")
            return False
        kind = self.cfg.runner.kind
        for f in dc_fields(self.cfg):
            if f.name not in self._CFG_KEEP:
                setattr(self.cfg, f.name, getattr(new, f.name))
        if self.cfg.runner.kind != kind:
            self.cfg.runner.kind = kind
            self.notify(f"{self.cfg.name}: runner.kind changes need a restart (`koi down && koi up`)", push=False)
        self.board.statuses = Board.for_config(self.cfg).statuses  # the workflow may have changed
        self.store.event("config_reload", self.cfg.name)
        self.notify(f"{self.cfg.name}: settings reloaded from koi.yaml", push=False)
        return True

    def tick_steps(self, phase: str) -> list[tuple]:
        """This project's steps of one loop turn, as (callable, activity) pairs, shared by `Engine.tick` and
        `Supervisor.tick` (`koi up`) so the two loops cannot drift apart: phase "before" runs before scheduling,
        "after" after it. Add a new per-tick step here, never to one loop only."""
        if phase == "before":
            return [(self.reload_config, "reloading config"),
                    (lambda: routines.watch(self), "watching routines"),
                    (self.ensure_work_branch, "updating in-flight branches"),
                    (self.drop_infra_floors, None),
                    (self._defaults_notice, None),
                    (self._poll_bot, "reading Telegram"),
                    (self.check_runs, "checking runs"),
                    (self.poll_background, "finishing merges"),
                    (self.resume_checks, "starting full checks"),
                    (self.sync_remote, "updating in-flight branches"),
                    (self.runner_gate_tick, "probing Docker"),
                    (self.mcp_health_tick, "checking MCP servers")]
        if phase == "after":
            return [(self._mirror_flush, "syncing issues"),
                    (lambda: self.brain_housekeeping() if self.is_paused() else None, "brain upkeep"),
                    (self._weekly_overhead_safe, None),
                    (self.run_idle_jobs, "running idle jobs"),
                    (self.auto_release, "checking for a release"),
                    (self._scan_outcomes, "checking outcomes"),
                    (self._idle_work, None),
                    (self.report_broken, None),
                    (self.update_state, None),
                    (self.maybe_daily_digest, "daily digest")]
        raise ValueError(f"unknown tick phase {phase!r}")

    def tick(self) -> None:
        """One turn of `koi up` for this project alone (a one-project Supervisor); used by tests and helpers."""
        self._solo_supervisor().tick_engines()
















    # ------------------------------------------------------------- state
    def project_state(self) -> tuple[str, str]:
        """(state, detail): working | waiting | paused | blocked | idle."""
        active = self.store.active_runs()
        if active:
            return "working", f"{len(active)} agent(s) working"
        if self._merges:
            return "working", "merging " + ", ".join(
                f"{c['ticket']}: {'resolving conflicts' if c['kind'] == 'rules' else 'running tests'}"
                for c in self._merges.values())
        if self._runner_gate_closed():
            g = runner_health.load_gate()
            return "paused", f"Docker cannot start containers: {g.get('reason', '?')}. Likely fix: {g.get('hint', '?')}"
        if self.store.get("paused") == "1":
            return "paused", "paused by you"
        tickets = self.board.tickets()
        open_ = [t for t in tickets if t.status not in ("done", "split")]
        until = self.paused_until()
        if until and until > dt.datetime.now(dt.timezone.utc) and any(t.status in self.active for t in open_):
            return "waiting", f"waiting for usage/budget until {times.token(until)}"
        if not open_:
            return "idle", "no more work: send me an idea"
        if any(t.status in self.active + self.human_stages for t in open_):
            return "working", "work queued"
        return "blocked", f"{len(open_)} ticket(s) need you"

    def update_state(self) -> None:
        state, detail = self.project_state()
        previous = self.store.get("project_state")
        if state != previous:
            self.store.set("project_state", state)
            if state == "idle" and previous is not None:
                self.notify(f"{self.cfg.name}: all work is done. Send me an idea (dashboard, Telegram or "
                            f"`koi idea \"...\"`).", kind="idle")
            elif state == "blocked":
                self.notify(f"{self.cfg.name}: nothing koi can do on its own; {detail}.", kind="blocked")

    def shutdown(self) -> None:
        """Stop active runs; their work is kept and the stage restarts later without counting as an attempt."""
        self.stop_runs(pause=False)
        stop = getattr(self.runner, "stop_command", lambda name: None)
        self.background.cancel_all(lambda key: stop(key.replace("merge:", "merge-", 1).replace("rules:", "merge-", 1))
                                   if not key.startswith(("refresh:", "sweep:")) else None)
        for tid in list(self._refreshing):
            shutil.rmtree(self.cfg.runs_dir / f"integrate-{tid}", ignore_errors=True)
        self._refreshing.clear()
        self._sweep_jobs.clear()
        for c in self._merges.values():  # tickets stay ready_to_merge: the next start merges them again
            shutil.rmtree(c["ws"], ignore_errors=True)
        self._merges.clear()
        self.notify("koi stopped", push=False)

    def stop_runs(self, pause: bool = True) -> int:
        """Stop every active run (work is kept, not counted as an attempt); optionally pause scheduling."""
        runs = self.store.active_runs()
        for run in runs:
            self.runner.stop(run["handle"])
            self.finish_run(run, interrupted=True)
        if pause:
            self.store.set("paused", "1")
        return len(runs)

    # ------------------------------------------------------------- scheduling
    @property
    def active(self) -> tuple[str, ...]:
        return active_statuses(self.cfg.workflow)

    @property
    def human_stages(self) -> tuple[str, ...]:
        return tuple(s.id for s in self.cfg.workflow.stages if s.kind == "human")

    def role_for(self, t: Ticket) -> str | None:
        return role_for(t, self.cfg.workflow)

    def _stage(self, t: Ticket, role: str | None = None) -> Stage:
        """The workflow stage a ticket is in (a made-up agent stage if the status is not in the workflow).

        With `role`: if the ticket is not in a stage that runs that role (a hand-edited board), the default
        workflow's stage for it stands in, so built-in result handling still has somewhere to go."""
        stage = self.cfg.workflow.get(t.status)
        if role and (stage is None or (role not in stage.roles and not (role in CODING_ROLES and stage.kind != "human"))):
            stage = next((s for s in default_workflow().stages if role in s.roles), stage)
        return stage or Stage(id=t.status)

    def _role_cfg(self, role: str) -> RoleConfig:
        """Settings of a role; a custom role without a `roles:` entry gets the defaults."""
        return self.cfg.roles.setdefault(role, RoleConfig())

    def _decide(self, kind: str, choice: str, reason: str, tid: str | None = None, data: dict | None = None,
                once: bool = False) -> None:
        """Record one decision (`Store.decision`). `once`: skip when the same choice was just recorded for
        this kind and ticket (holds that are re-evaluated every tick)."""
        if once:
            seen = self.__dict__.setdefault("_decided", {})
            if seen.get((kind, tid)) == choice:
                return
            seen[(kind, tid)] = choice
        self.store.decision(kind, choice, reason, tid, data)

    def _hold(self, code: str, text: str, tid: str | None = None, blocks: str = "start", clears_when: str = "",
              stage: str | None = None, data: dict | None = None) -> None:
        """Record why a rule holds, skips or limits a start this tick (the queue contract, docs/queue.md).
        `tid` None = the reason holds every ticket. Never raises: an explanation must not change the flow."""
        try:
            self.reasons.add(code, text, [tid] if tid else [], blocks, clears_when, stage, data)
        except Exception:
            pass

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
            elif self._landing:
                hold("merge_lane", f"one lane: {self._landing} is landing", f"{self._landing} has landed")
            elif self._merges and not slot_free:
                hold("merge_slots", f"{', '.join(sorted(self._merges))} already merging: no room for another "
                     "(max_background or machine load)", "a merge in flight ends")
            elif self._merges:
                hold("merge_lane", f"one lane: {', '.join(sorted(self._merges))} merging", "that merge ends")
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
                if self.store.get(f"check:{t.id}") and all(x["ticket_id"] != t.id for x in runs):
                    runs.append({"ticket_id": t.id, "role": "check", "since": None, "model": "no AI"})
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
            self.store.set("queue", json.dumps(snap))
        except Exception as e:
            self.store.event("queue_error", f"{type(e).__name__}: {e}")

    def _first_coding_status(self) -> str | None:
        wf = self.cfg.workflow
        return next((s.id for s in wf.stages if any(r in CODING_ROLES for r in s.roles)), None)

    IMAGE_ROLES = ("uiux", "tester")  # roles that need the browser in the agent image

    def retry(self, tid: str) -> Ticket:
        ops.retry(self.board, tid, workflow=self.cfg.workflow)
        return self.board.get(tid)

