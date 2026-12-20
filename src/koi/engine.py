"""The coordinator engine: plain code, no tokens.

Every tick: collect finished runs, sync with the remote now and then, start new runs if the
budget allows, release when due (`git.release: auto`). All ticket status changes happen here.
"""

from __future__ import annotations

import datetime as dt
import fnmatch
import hashlib
import json
import os
import random
import re
import shutil
import threading
import time
import traceback
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, fields as dc_fields
from pathlib import Path
from typing import Any

from koi import budget as budget_mod
from koi.background import BackgroundPool
from koi import autoideas
from koi import sweep as sweep_mod
from koi import mcp as mcp_mod, skills as skills_mod
from koi import modelstats, overhead
from koi import brain as brain_mod
from koi import brainmaint, skeleton, stagectx
from koi import transcript
from koi import runner_health
from koi import queue as queue_mod
from koi import coauthor, conflicts, executors, fallback, gitclean, gitops, human_actions, jobs, ops, paths, prompts, routines
from koi import runners as runners_mod
from koi.board import Board, BrokenTicketError, Ticket, normalize_kind, parse as parse_ticket
from koi import config as config_mod
from koi.executors import Usage, parse_stream_json
from koi.config import TIERS, Config, RoleConfig
from koi.notify import Notifier
from koi.runners import RunSpec
from koi.store import Store
from koi.workflow import END, NEEDS_HUMAN, Stage, Workflow, default_workflow
from koi.telegram import TelegramBot, UrllibTransport, describe_error
from koi.engine_parts.common import (
    ACTIVE_STATUSES,
    CODING_ROLES,
    DIGEST_EVERY_H,
    DIGEST_HOUR,
    HOLDING_STATUSES,
    IDLE_STATES,
    INFRA_OUTCOMES,
    INTEGRATE_STATUSES,
    LIMIT_TEXT,
    MAX_CONTINUATIONS,
    MAX_HOST_RESTARTS,
    MAX_INFRA_FAILURES,
    RESOLVER_TRIES,
    RISKS,
    StreamStats,
    USAGE_WARN_AFTER,
    _brain_areas,
    _child_priority,
    _coding_complexity,
    _coding_roles,
    _norm_path,
    _now,
    _pr_body,
    _tail,
    active_statuses,
    holding_statuses,
    integrate_statuses,
    parse_stream,
    read_result,
    role_for,
    touches_overlap,
)  # noqa: F401  re-exports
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


class Engine(IdleMixin, HousekeepingMixin, IntegrateMixin, ReleaseMixin, AutoReleaseMixin, ResolverMixin,
             ShippingMixin, HotfixMixin, MergeMixin, MergeCompleteMixin, RunStartMixin, RunsMixin, OutcomesMixin,
             ChecksMixin, VerdictsMixin):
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
                    (self.runner_gate_tick, "probing Docker")]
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
            return "waiting", f"waiting for usage/budget until {until.astimezone():%a %H:%M}"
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
    def paused_until(self) -> dt.datetime | None:
        value = self.store.get("paused_until")
        return dt.datetime.fromisoformat(value) if value else None

    def is_paused(self) -> bool:
        """Human pause or usage pause (both stop AI stages; only the human pause stops command stages too)."""
        return self.store.get("paused") == "1" or self.usage_paused()

    def usage_paused(self) -> bool:
        """True while `paused_until` is in the future (waiting for tokens); an expired pause is cleared here."""
        until = self.paused_until()
        if until and dt.datetime.now(dt.timezone.utc) < until:
            return True
        if until:
            self.store.set("paused_until", None)
            self.notify("Resuming after the pause.", kind="resume")
        return False

    # ---------------------------------------------------------- workflow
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

    def _start_reason(self, t: Ticket, role: str) -> str:
        why = []
        if t.kind == "bug":
            why.append("bug fixes go first")
        depth = self.cfg.workflow.depth(t.status)
        if depth > 0:
            why.append(f"already at {t.status}, closer to done")
        why.append(f"priority {t.priority}")
        if t.touches:
            why.append(f"touches {len(t.touches)} path(s), under the same-file cap of {self.cfg.limits.max_same_file}")
        return f"{role} starts: " + ", ".join(why)

    IMAGE_ROLES = ("uiux", "tester")  # roles that need the browser in the agent image

    def image_rebuild_holds(self, role: str, now=None, image_state=None) -> bool:
        """True when `role` must wait: it needs the image, which is stale or lacks its browser label, and its rebuild job is due."""
        if role not in self.IMAGE_ROLES or self.cfg.runner.kind != "docker":
            return False
        job = jobs.REGISTRY.get("image_rebuild")
        if job is None or not jobs.enabled(self, job):
            return False
        from koi import lifecycle
        st = (image_state or lifecycle.image_state)(self.cfg.runner.image)
        if not (st.get("exists") and (st.get("stale") or st.get("label_missing"))):
            return False
        nxt = jobs.next_run(job, jobs.load_state(self, job.name), now or jobs.utcnow())
        return nxt is None or (now or jobs.utcnow()) >= nxt or bool(jobs.load_state(self, job.name).get("running"))

    def candidates(self) -> list[tuple[Ticket, str]]:
        """Tickets that could start a run now, in order, respecting per-role limits and ticket budgets.

        Finish before starting (T-300): conflict resolvers for parked merges are not candidates; `schedule()`
        starts them first and reserves their slot. More than limits.max_merging tickets in Merging hold new builds."""
        self.file_capped = 0  # T-299: tickets held this tick by limits.max_same_file (the speed sentence's cause)
        if self.store.get("paused") == "1":
            self._hold("paused", "koi is paused: nothing starts", clears_when="until you resume (koi resume)")
            return []
        if self._runner_gate_closed():  # Docker itself is broken: no run of any kind can start
            self._hold("docker_gate", "Docker is not working: no run can start",
                       clears_when="when Docker answers again")
            return []
        only_commands = self.usage_paused()  # waiting for tokens: only shell-command stages may start
        tickets = self.board.tickets()
        active = self.store.active_runs()
        busy = {r["ticket_id"] for r in active}
        per_role: dict[str, int] = {}
        for r in active:
            per_role[r["role"]] = per_role.get(r["role"], 0) + 1
        # tickets whose branches are in flight; a fresh ticket waits only when max_same_file of them share a file
        _, waiting = ops.plan_queue(tickets, busy, self.cfg.limits.plan_ahead)
        waiting_ids = {t.id for t in waiting}
        cap = max(1, int(self.cfg.limits.max_same_file))
        holders = [(t.id, ops.effective_touches(self.cfg.repo, t)) for t in tickets
                   if t.status in holding_statuses(self.cfg.workflow) and t.meta.get("branch") and t.touches]
        holders = [(hid, ht) for hid, ht in holders if ht]

        def is_fresh(t: Ticket) -> bool:
            return self.role_for(t) in CODING_ROLES and not t.meta.get("branch") and bool(t.touches)

        def overlap_count(t: Ticket) -> int:
            if not is_fresh(t):
                return 0
            mine = ops.effective_touches(self.cfg.repo, t)
            return sum(1 for hid, ht in holders if hid != t.id and touches_overlap(mine, ht))

        def at_cap(t: Ticket) -> bool:
            for pat in ops.effective_touches(self.cfg.repo, t):
                if sum(1 for hid, ht in holders if hid != t.id and touches_overlap([pat], ht)) >= cap:
                    return True
            return False

        pairs = self._pingpong_pairs()

        def pp_hold(t: Ticket) -> str:
            """The pair (as 'A+B') whose files this new, `touches`-declaring ticket overlaps, else ''."""
            if not pairs or not t.touches or t.meta.get("branch"):
                return ""
            for a, b, fl in pairs:
                if t.id not in (a, b) and touches_overlap(ops.effective_touches(self.cfg.repo, t), fl):
                    return f"{a}+{b}"
            return ""

        merging = sum(1 for x in tickets if x.status == "ready_to_merge")
        wip_full = merging > max(0, int(getattr(self.cfg.limits, "max_merging", 2)))
        out = []
        # `touches` is a preference (non-overlapping first within a priority) plus a cap per file
        remaining = []
        status_of = {x.id: x.status for x in tickets}
        for t in tickets:
            if t.id in busy:
                continue
            if self.store.get(f"check:{t.id}"):
                self._hold("check_running", "the full check is running; the ticket moves on when it ends",
                           t.id, clears_when="when the check finishes")
            elif self.ready(t, tickets):
                remaining.append(t)
            elif t.status in self.active:
                open_deps = [d for d in t.depends_on if status_of.get(d) != "done"]
                self._hold("depends_on", "waits for " + ", ".join(open_deps), t.id,
                           clears_when="when " + ", ".join(open_deps) + " is done", data={"deps": open_deps})
            elif t.status not in ("done", "dropped", "split", "ready_to_merge", END):
                self._hold(f"status:{t.status}", f"is {t.status.replace('_', ' ')}: koi does not start it", t.id,
                           clears_when="when a person moves it on" if t.status == NEEDS_HUMAN else "")
        self.ranked = []
        while remaining:
            # order: bug fixes first, then priority (1 before 5), then closer to done (later workflow
            # stage), then fewer overlapping files (touches), then ticket number (T-232)
            keys = {x.id: {"bug": x.kind == "bug", "priority": x.priority,
                           "depth": self.cfg.workflow.depth(x.status), "overlap": overlap_count(x) > 0,
                           "number": x.number} for x in remaining}
            t = min(remaining, key=lambda x: queue_mod.sort_tuple(keys[x.id]))
            remaining.remove(t)
            role = self.role_for(t)
            self.ranked.append({"id": t.id, "rank": len(self.ranked) + 1, "key": keys[t.id], "role": role})
            if role is None:
                self._hold("no_role", "no agent is set for this stage", t.id)
                continue
            if per_role.get(role, 0) >= self._role_cfg(role).max_parallel:
                self._hold("role_limit", f"{per_role.get(role, 0)} {role} run(s) already; limit is "
                           f"{self._role_cfg(role).max_parallel}", t.id, clears_when=f"when a {role} run ends",
                           data={"role": role})
                continue
            if only_commands and not self.is_command_role(role) and not self.fallback_tool(t, role) \
                    and not self.is_unmetered_by_claude(t, role):
                until = self.paused_until()
                self._hold("usage_gate", "waiting for tokens: only shell-command stages run", t.id,
                           clears_when=f"at {until.astimezone().strftime('%a %H:%M')}" if until else "")
                continue
            if wip_full and role in CODING_ROLES:
                self._hold("wip_full", f"{merging} tickets wait in Merging (limit {self.cfg.limits.max_merging})",
                           t.id, clears_when="when the Merging queue shrinks", stage=self._first_coding_status(),
                           data={"merging": merging})
                self._decide("start", "wait", f"build waits: {merging} tickets wait in Merging "
                             f"(limits.max_merging={self.cfg.limits.max_merging})", t.id, once=True)
                continue
            if self.image_rebuild_holds(role):
                self._hold("image_rebuild", f"{role} waits: the agent image is stale and is being rebuilt", t.id,
                           clears_when="when the image rebuild ends")
                self._decide("start", "wait", f"{role} waits: the agent image is stale and is being rebuilt",
                             t.id, once=True)
                if routines.load_state(self, "image_rebuild_after_release").get("last_result") != f"{role} held":
                    routines.report(self, "image_rebuild_after_release", True, f"{role} held")
                continue
            if held_by := pp_hold(t):
                self._hold("pingpong", f"its files overlap the conflicting pair {held_by}", t.id,
                           clears_when="when both landed", data={"pair": held_by})
                self._decide("start", "wait", f"{role} waits: its files overlap the ping-pong pair {held_by} "
                             "(they conflicted twice); it starts when both landed", t.id, once=True)
                continue
            if t.id in waiting_ids:  # just-in-time planning: enough tickets are planned ahead already
                self._hold("plan_ahead", f"enough tickets are planned ahead (limit {self.cfg.limits.plan_ahead})",
                           t.id, clears_when="when a planned ticket starts building")
                continue
            if self.budget.ticket_over_budget(t.id):
                self._hold("ticket_budget", "the ticket budget is used up", t.id)
                self._needs_human(t, f"ticket budget of ${self.cfg.billing.per_ticket_usd:.2f} used up")
                continue
            fresh = is_fresh(t)
            if fresh and at_cap(t):
                held = sorted({hid for hid, ht in holders if hid != t.id
                               and touches_overlap(ops.effective_touches(self.cfg.repo, t), ht)})
                self._hold("same_files", f"{cap} tickets in flight already touch the same files: "
                           + ", ".join(held), t.id, clears_when="when one of them merges",
                           data={"holders": held, "cap": cap})
                self.file_capped += 1
                self._decide("start", "wait", f"{role} waits: max_same_file={cap} tickets in flight already "
                             "touch the same files", t.id, once=True)
                continue
            if fresh:
                holders.append((t.id, ops.effective_touches(self.cfg.repo, t)))
            per_role[role] = per_role.get(role, 0) + 1
            out.append((t, role))
        return out

    def is_unmetered_by_claude(self, t: Ticket, role: str) -> bool:
        """True when this ticket's next run uses a tool billed outside the Claude subscription (e.g. codex)."""
        if self.is_command_role(role):
            return False
        try:
            return executors.get(self._tool(self._stage(t, role))).needs.billing == "api" \
                and self._tool(self._stage(t, role)) != executors.DEFAULT
        except executors.UnknownExecutorError:
            return False

    def try_start_unmetered(self, t: Ticket, role: str) -> bool:
        """Start a run on a non-Claude-billed tool if its own caps (budget.tool_gate) allow it."""
        tool = self._tool(self._stage(t, role))
        g = budget_mod.tool_gate(self.cfg, self.store, tool)
        if g.allowed == 0:
            if g.reason != self._tool_gate_reason.get(tool):
                self._tool_gate_reason[tool] = g.reason
                self.store.event("budget", g.reason)
            self._hold("tool_gate", g.reason or f"the {tool} budget is used up", t.id,
                       clears_when=f"at {g.resume_at.astimezone().strftime('%a %H:%M')}" if g.resume_at else "")
            return False
        self._tool_gate_reason.pop(tool, None)
        return self.try_start(t, role)

    @staticmethod
    def is_command_role(role: str) -> bool:
        """The role `role_for` gives a ticket in a `tool: command` stage (it has no prompt and no cost)."""
        return role == "command"

    def fallback_tool(self, t: Ticket, role: str) -> str | None:
        """The fallback tool this ticket's next stage may run on while the usage gate is closed, or None."""
        try:
            stage = self._stage(t)
            return fallback.choose(self.cfg, stage, t.meta, stage.tool or self.cfg.tool, gate_closed=True)
        except Exception:
            return None

    def start_fallbacks(self, cands: list[tuple[Ticket, str]], slots: int) -> int:
        """Start the candidates that may run on the fallback tool (gate closed). Returns how many started."""
        n = 0
        for t, role in cands:
            if n >= slots:
                break
            tool = None if self.is_command_role(role) else self.fallback_tool(t, role)
            if tool and self.try_start(t, role, tool_override=tool):
                n += 1
                routines.report(self, "fallback_tool", True, f"{t.id} {role} started on {tool}")
        return n

    def try_start(self, t: Ticket, role: str, tool_override: str | None = None) -> bool:
        try:
            self.start_run(t, role, tool_override)
            self.started_tick.append(t.id)
            return True
        except (executors.UnknownExecutorError, executors.McpUnsupportedError) as e:  # a tool this koi cannot run: a human picks another one
            self.notify(f"{t.id}: could not start {role}: {e}", t.id, kind="error")
            self._needs_human(t, str(e))
            return False
        except runner_health.InfraError as e:  # Docker is broken, not the ticket: no attempt, no escalation
            self._runner_infra(e.problem, t.id)
            return False
        except Exception as e:
            self.notify(f"{t.id}: could not start {role}: {e}", t.id, kind="error")
            self._infra_fail(t, role, f"could not start: {e}")
            return False

    # ------------------------------------------------------------ docker gate (T-321)
    def _runner_gate_closed(self) -> bool:
        return self.cfg.runner.kind == "docker" and bool(runner_health.load_gate().get("closed"))

    def _infra_command(self, code: int, output: str, tid: str | None = None) -> bool:
        """A test command's result that is Docker's failure, not the ticket's (exit 125 + daemon error): close the
        gate and return True; the caller keeps the ticket where it is and retries once the gate opens."""
        if self.cfg.runner.kind != "docker":
            return False
        problem = runner_health.infra_result(code, output)
        if problem is None:
            return False
        self._runner_infra(problem, tid)
        return True

    def _runner_infra(self, problem, tid: str | None = None) -> None:
        """A run could not start because Docker is broken: close the machine-wide gate; the first to see it
        notifies (once), the others only log."""
        now = dt.datetime.now(dt.timezone.utc)
        hint = runner_health.hint_for(problem)
        if runner_health.close_gate(problem, now):
            self.notify(f"Docker cannot start containers: {problem.reason}. Likely fix: {hint}. koi stopped "
                        "starting runs and retries by itself.", tid, kind="infra")
            self.store.event("runner_gate", f"closed: {problem.kind}: {problem.reason}", tid)
            self._decide("start", "wait", f"Docker cannot start containers: {problem.reason}", tid)
            try:
                n = len(runner_health.cleanup_failed())
                self.store.event("runner_gate", f"removed {n} failed container(s)", tid)
            except Exception as e:  # noqa: BLE001
                self.store.event("runner_gate", f"cleanup failed: {e}", tid)
        else:
            self.store.event("runner_gate", f"still closed: {problem.kind}", tid)

    def runner_gate_tick(self) -> None:
        """While the gate is closed and a probe is due, probe Docker; reopen when it works. Never raises."""
        try:
            if not self._runner_gate_closed():
                return
            now = dt.datetime.now(dt.timezone.utc)
            state = runner_health.load_gate()
            if not runner_health.probe_due(state, now):
                return
            ok, detail = runner_health.probe(self.cfg.runner.image, timeout=30)
            if ok:
                if runner_health.open_gate():
                    self.notify("Docker works again: koi resumes runs.", kind="resume")
                    self.store.event("runner_gate", "opened: probe succeeded")
                    n = len(runner_health.cleanup_failed())
                    self.store.event("runner_gate", f"removed {n} failed container(s)")
            else:
                if detail:
                    state["reason"] = str(detail)[:200]
                runner_health.note_probe_failed(state, now)
                self.store.event("runner_gate", f"probe failed, next at {state.get('next_probe')}")
        except Exception as e:  # noqa: BLE001
            self.store.event("runner_gate", f"probe error: {type(e).__name__}: {e}")

    def running_for_gate(self) -> int:
        """Running agents the budget gate counts: all projects when the budget is shared, else this project."""
        if self.running_total is not None:
            return self.running_total()
        return len(self.store.active_runs())

    def note_gate(self, gate) -> None:
        """Record a budget gate evaluation: events on reason changes, and the usage-read warning.

        A single failed `/usage` read is normal (e.g. right after a reboot), so the warning waits for
        USAGE_WARN_AFTER consecutive failed reads; the first readable result clears it.
        """
        unknown = "usage unknown" in gate.reason
        misses = getattr(self.budget, "read_failures", 0)
        if unknown and misses >= USAGE_WARN_AFTER and not self._usage_warned:
            self._usage_warned = True
            self.notify("Can't read your Claude usage (`koi usage` to check). Running 1 agent at a time "
                        "without the reserve. Log in with `claude` on this machine so koi can see your limits.",
                        kind="budget")
        elif not unknown and self._usage_warned:
            self._usage_warned = False
            self.notify("Claude usage is readable again. Normal budget limits apply.", kind="budget")
        if gate.reason != self._last_gate_reason:
            self.store.event("budget", gate.reason)
            text = ops.gate_text(ops.gate_info_of(gate, self.cfg.billing.max_parallel, self.running_for_gate()),
                                 with_resume=False, with_setting=False)
            self._decide("pacing", f"{gate.allowed} slot(s)", text or gate.reason)
            self._last_gate_reason = gate.reason
        self._note_timing()
        for warning in getattr(self.budget, "warnings", lambda: [])():
            key = f"warned:{dt.date.today()}:{warning.split()[0]}"
            if not self.store.get(key):
                self.store.set(key, "1")
                self.notify(f"Budget warning: {warning}", kind="budget")

    def _note_timing(self) -> None:
        """Log one event when a usage window has no reset time (pacing falls to 1 agent) or its timing
        looks inconsistent; again only after the condition cleared in between."""
        check = getattr(self.budget, "unknown_reset_windows", None)
        u = self.budget.usage() if check and hasattr(self.budget, "usage") else None
        if u is None:
            return
        for kind, names, text in (
                ("unknown", check(u), "usage reset time unknown for {}: pacing to 1 agent"),
                ("inconsistent", self.budget.inconsistent_windows(u), "usage timing inconsistent for {}")):
            if names and not self._timing_warned.get(kind):
                self.store.event("usage_timing", text.format(", ".join(names)))
            self._timing_warned[kind] = bool(names)

    def _solo_supervisor(self):
        """The one-project `koi up` supervisor around this engine (lazy: supervisor imports engine)."""
        if self._solo_sup is None:
            from koi.supervisor import Supervisor
            self._solo_sup = Supervisor.solo(self)
        return self._solo_sup

    def schedule(self) -> None:
        """One-project case of `Supervisor.schedule` (the only scheduler); used by tests and helpers."""
        self._solo_supervisor().schedule()

    def prepare_schedule(self) -> list[str]:
        """Steps before any start, run by Supervisor.schedule (T-323): close split
        parents, settle brain notes, finish-first. Returns the ids whose slot stays reserved for the resolver."""
        self.reasons.clear()
        self.ranked = []  # paused ticks return before candidates() sets it (no stale rank)
        self.started_tick = []
        self._close_split_parents()
        self._settle_brain_pending()
        return self._finish_first()

    def _finish_first(self) -> list[str]:
        """Finish before starting (T-300): retry merges parked for the conflict resolver (oldest first) before
        any new start, then return the parked ids whose next free slot stays reserved for the resolver."""
        if not self._parked_merge or not (self.cfg.git.auto_merge and self.cfg.limits.conflict_resolver):
            return []
        waiting = []
        for tid in sorted(self._parked_merge, key=lambda i: (len(i), i)):
            try:
                t = self.board.get(tid)
            except (KeyError, BrokenTicketError):
                continue
            if t.status != "ready_to_merge" or not t.meta.get("branch"):
                continue
            if self._resolver_blocker() is None and self.store.get("paused") != "1":
                others = [c for c, _ in self.candidates() if c.id != tid]
                self.merge(t)
                if tid not in self._parked_merge and others:
                    self._decide("resolver", "start", f"resolver for {tid} starts before {others[0].id} "
                                 "(finish before starting)", tid)
            try:
                if self.board.get(tid).status == "ready_to_merge" and tid in self._parked_merge:
                    waiting.append(tid)
            except (KeyError, BrokenTicketError):
                pass
        room = self.cfg.roles["resolver"].max_parallel - sum(
            r["role"] == "resolver" for r in self.store.active_runs())
        waiting = waiting[:max(0, room)]
        if waiting:
            self.store.set("resolver_reserved", ",".join(waiting))
        elif self.store.get("resolver_reserved"):
            self.store.set("resolver_reserved", None)
        return waiting

    def _close_split_parents(self) -> None:
        """A split parent becomes done once every child is done or dropped (once: it leaves `split`)."""
        tickets = self.board.tickets()
        for t in tickets:
            if t.status != "split":
                continue
            kids = [c for c in tickets if str(c.meta.get("parent") or "") == t.id]
            # A split parent with no children at all has nothing to wait for, so it closes too.
            if any(c.status not in ("done", "dropped") for c in kids):
                continue
            why = self._blocking_why(t.id)
            self.board.update(t.id, status="done", log=f"all {len(kids)} parts done: {t.id} is done")
            if why:
                self._needs_human(self.board.get(t.id), why, return_to="done")
            else:  # held back (needs_human): its folder is settled once a human sets it done
                ops.settle_brain(self.cfg, self.store, self.board.get(t.id))

    def _settle_brain_pending(self) -> None:
        """Settle brain notes still pending for done or dropped tickets (older runs, `koi done`, drops)."""
        if not self.cfg.brain.enabled:
            return
        for t in ops.settled_pending(self.cfg, self.board):
            ops.settle_brain(self.cfg, self.store, t)

    def ready(self, t: Ticket, tickets: list[Ticket]) -> bool:
        if t.status not in self.active:
            return False
        status = {x.id: x.status for x in tickets}
        return all(status.get(dep) == "done" for dep in t.depends_on)

    def _pause_for(self, reason: str, resume_at: dt.datetime | None) -> None:
        resume_at = resume_at or dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=30)
        try:
            prev = self.paused_until()
        except ValueError:
            prev = None
        fresh = prev is None or prev <= dt.datetime.now(dt.timezone.utc)
        self.store.set("paused_until", resume_at.astimezone(dt.timezone.utc).isoformat())
        local = resume_at.astimezone().strftime("%a %H:%M")
        self.notify(f"Pausing: {reason}. Resuming at {local}.", kind="pause")
        if fresh:
            self._decide("pacing", "pause", f"{reason}; resuming at {local}")
        if fresh:
            self.send_digest()

    # ------------------------------------------------------------------- runs
    def _failures(self, t: Ticket, role: str) -> int:
        failures = int(t.meta.get("attempts") or 0)
        if role in CODING_ROLES:
            failures += int(t.meta.get("bounces") or 0)
        if role == "planner":
            failures += int(t.meta.get("replans") or 0)
        return failures

    def _complexity(self, t: Ticket) -> str:
        m = self.cfg.models
        complexity = str(t.meta.get("complexity") or m.default_complexity)
        return complexity if complexity in TIERS else m.default_complexity

    def _floor(self, t: Ticket, role: str) -> int | None:
        """The kept tier floor of `role` on this ticket (`min_tiers[role]`; the old single `min_tier` counts for the current role)."""
        floors = t.meta.get("min_tiers")
        kept = floors.get(role) if isinstance(floors, dict) else None
        if kept not in TIERS and (role == t.role or role in CODING_ROLES):
            kept = t.meta.get("min_tier")
        return TIERS.index(kept) if kept in TIERS else None

    def _tier_index(self, t: Ticket, role: str, extra: int = 0, base: int | None = None,
                    failures: bool = True, floor: bool = True) -> int:
        """Tier for a role: routing by complexity -> risk floor -> one up per `escalate_after` failures -> kept floor.

        `extra` counts failures the ticket does not record (the resolver's failed tries). `base` replaces the
        routing tier (a learned choice, see choose_model). `failures=False`/`floor=False` leave that escalation out."""
        m = self.cfg.models
        if base is None:
            base = TIERS.index(m.routing.get(role, {}).get(self._complexity(t), "medium"))
        tier = base
        if t.meta.get("risk") == "sensitive":
            tier = max(tier, TIERS.index("medium"))
        if m.escalate and failures:
            nfail = self._failures(t, role)
            docs = min(int(t.meta.get("docs_bounces") or 0), nfail) if role in CODING_ROLES else 0
            step = max(1, m.escalate_after)
            # the resolver's own retry (extra) always steps up one tier, as documented for conflicts
            plain_step = (nfail - docs) // step
            # a stage always escalates at least once before it uses up its attempts (T-358)
            attempts = int(t.meta.get("attempts") or 0)
            last_chance = attempts >= 1 and attempts >= self.cfg.limits.max_attempts - 1
            code_tier = tier + (max(plain_step, 1) if last_chance else plain_step)
            # docs-only bounces count too, but never lift the tier above medium
            docs_tier = min(tier + nfail // step, max(tier, TIERS.index("medium")))
            tier = min(max(code_tier, docs_tier) + extra, len(TIERS) - 1)
        kept = self._floor(t, role) if floor else None
        if kept is not None:
            tier = max(tier, kept)
        return tier

    def _plain_steps(self, t: Ticket, role: str) -> int:
        """Tiers the ordinary failure count alone would add (without the last-attempt rule)."""
        nfail = self._failures(t, role)
        docs = min(int(t.meta.get("docs_bounces") or 0), nfail) if role in CODING_ROLES else 0
        step = max(1, self.cfg.models.escalate_after)
        return (nfail - docs) // step

    def choose_model(self, t: Ticket, role: str) -> tuple[str, str]:
        """(model, reason). A fixed ticket or role model wins; else default routing, refined by what the
        run history says is good enough (modelstats). Escalation and the kept floor lift it; the reason says which."""
        model, reason, _ = self._model_plan(t, role)
        return model, reason

    def _model_plan(self, t: Ticket, role: str) -> tuple[str, str, bool]:
        """(model, reason, escalated). `escalated` = the tier is above what routing/learning alone would pick,
        because of this stage's failures or a kept floor; such runs never teach modelstats (T-290)."""
        fixed = str(t.meta.get("model") or "auto")
        if fixed != "auto":
            return fixed, "fixed by ticket", False
        if self.cfg.roles[role].model != "auto":
            return self.cfg.roles[role].model, f"fixed by {role} config", False
        m = self.cfg.models
        complexity = self._complexity(t)
        risk = str(t.meta.get("risk") or "normal")
        plain = self._tier_index(t, role, failures=False, floor=False)  # routing + risk floor
        default = self._tier_index(t, role)
        failures = self._failures(t, role)
        lc = m.learning
        pick, pick_reason = plain, f"default routing: {role} {complexity}/{risk} → {m.model(TIERS[plain])}"
        choice = None
        if lc.enabled:
            try:
                table = modelstats.scores(self.store, half_life_days=lc.half_life_days)
                names = [m.model(x) for x in TIERS]
                roll = self._explore_roll()
                stuck = modelstats.out_of_turns(self.store)
                choice = modelstats.choose(table, "claude", role, complexity, risk, names, default, lc, roll, failures, stuck=stuck)
                base_choice = modelstats.choose(table, "claude", role, complexity, risk, names, plain, lc, roll, 0, stuck=stuck)
            except Exception as e:  # learning must never stop a run from starting
                self.store.event("learning_error", f"model learning failed: {e}", t.id)
                choice = base_choice = None
            if base_choice is not None and base_choice.kind != "explore":
                pick = self._tier_index(t, role, base=base_choice.tier, failures=False, floor=False)
                pick_reason = base_choice.reason
        tier = default
        if choice is not None:
            tier = self._tier_index(t, role, base=choice.tier)
            if failures or risk == "sensitive":
                tier = max(tier, default)
            if choice.kind == "explore" and tier != choice.tier:
                tier = default
        if tier > pick:
            lower = m.model(TIERS[pick])
            if failures and self._tier_index(t, role, floor=False) > pick:
                why = f"{failures} failure{'s' if failures != 1 else ''} of {lower} on this stage"
                if self._tier_index(t, role, floor=False) > pick and self._plain_steps(t, role) == 0:
                    why += "; the last allowed attempt runs one tier up"
                last = t.meta.get("last_failure")
                if last:
                    why += f" (last: {last})"
                return m.model(TIERS[tier]), f"escalated to {m.model(TIERS[tier])}: {why}", True
            fw = (t.meta.get("floor_why") or {}).get(role) if isinstance(t.meta.get("floor_why"), dict) else None
            kept_why = fw or f"model-quality failures of this {role} stage"
            return (m.model(TIERS[tier]),
                    f"escalated to {m.model(TIERS[tier])}: kept floor"
                    + (f" ({kept_why})" if fw else f" after a re-plan ({kept_why})"), True)
        if choice is not None and tier == choice.tier:
            return m.model(TIERS[tier]), choice.reason, False
        if tier == pick:
            return m.model(TIERS[tier]), pick_reason, False
        return m.model(TIERS[tier]), f"default routing: {role} {complexity}/{risk} → {m.model(TIERS[tier])}", False

    def model_for(self, t: Ticket, role: str) -> str:
        """Pick the lightest model that fits (see _tier_index, choose_model)."""
        return self.choose_model(t, role)[0]

    def _explore_roll(self) -> float:
        return random.random()

    def _tool(self, stage: Stage) -> str:
        """The executor a stage's runs use: the stage's `tool`, else the project's. Unknown names raise
        UnknownExecutorError before any run record is written (try_start sends the ticket to needs_human)."""
        tool = stage.tool or self.cfg.tool
        try:
            executors.get(tool)
        except executors.UnknownExecutorError as e:
            raise executors.UnknownExecutorError(f"cannot run stage {stage.id}: {e}") from None
        return tool

    # --------------------------------------------------------- human actions
    def retry(self, tid: str) -> Ticket:
        ops.retry(self.board, tid, workflow=self.cfg.workflow)
        return self.board.get(tid)

