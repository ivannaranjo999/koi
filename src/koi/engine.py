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

CODING_ROLES = ("programmer", "uiux")


def active_statuses(wf: Workflow) -> tuple[str, ...]:
    """Stages koi dispatches work for: agent stages and roleless automatic pick-up stages (not the end stage)."""
    return tuple(s.id for s in wf.stages
                 if s.id != END and (s.kind == "agent" or (s.kind == "automatic" and not s.roles)))


def holding_statuses(wf: Workflow) -> tuple[str, ...]:
    """Active stages whose ticket holds a branch in flight (everything except planning and pick-up)."""
    return tuple(s.id for s in wf.stages if s.id != END and s.kind == "agent" and "planner" not in s.roles)


def integrate_statuses(wf: Workflow) -> tuple[str, ...]:
    """Tickets whose branch koi brings up to date after each merge (integrate early); status never changes."""
    return holding_statuses(wf) + tuple(s.id for s in wf.stages if s.kind == "human") + ("needs_human", "paused")


# the default workflow's tuples (tests pin them to the historical values)
ACTIVE_STATUSES = active_statuses(default_workflow())
HOLDING_STATUSES = holding_statuses(default_workflow())
INTEGRATE_STATUSES = integrate_statuses(default_workflow())
DIGEST_HOUR = 8  # local hour from which the daily digest may go out (T-174)
DIGEST_EVERY_H = 20
USAGE_WARN_AFTER = 3  # consecutive failed reads of /usage before koi says it can't read your usage (T-119)
RESOLVER_TRIES = 2  # resolver runs per merge conflict (its tier, then one up) before the programmer rebases


def _norm_path(p: str) -> str:
    p = p.strip()
    while p.startswith("./"):
        p = p[2:]
    return p.rstrip("/")


def touches_overlap(a: list[str], b: list[str]) -> bool:
    """True if any path/glob in a may match the same files as one in b (globs either way, directory prefixes)."""
    for x in map(_norm_path, a):
        for y in map(_norm_path, b):
            if not x or not y:
                continue
            if (fnmatch.fnmatchcase(x, y) or fnmatch.fnmatchcase(y, x)
                    or y.startswith(x + "/") or x.startswith(y + "/")):
                return True
    return False
IDLE_STATES = ("idle", "blocked")
LIMIT_TEXT = re.compile(r"usage limit|rate.?limit|limit (?:reached|exceeded)|out of (?:extra )?usage|credit", re.I)


StreamStats = Usage  # kept for older callers


def parse_stream(path: Path) -> StreamStats:
    """Claude Code stream-json -> usage (thin wrapper over the claude executor)."""
    return parse_stream_json(path)


MAX_CONTINUATIONS = 3  # runs per stage that ran out of turns (max_turns): continued on the same model, not failed
MAX_HOST_RESTARTS = 3  # consecutive host_restart runs before a lost run counts as a failure
MAX_INFRA_FAILURES = 3  # infrastructure failures in a row before a human is asked (never the planner, never a bigger model)
# Run outcomes that say nothing about the model: they never count for attempts, escalation or a kept floor.
INFRA_OUTCOMES = frozenset({"infra", "start_failed", "host_restart", "stopped", "limit", "no_credential"})


def read_result(out: Path) -> dict[str, Any]:
    try:
        data = json.loads((out / "result.json").read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _coding_roles(raw: Any) -> list[str]:
    """Valid coding roles from a list (or single value), in order, without duplicates."""
    items = raw if isinstance(raw, list) else ([raw] if raw else [])
    return list(dict.fromkeys(r for r in (str(x).strip() for x in items) if r in CODING_ROLES))


def role_for(t: Ticket, wf: Workflow | None = None) -> str | None:
    """The role whose run a ticket needs next, from its stage: the stage's first role (a coding role is the
    ticket's own `role`); a roleless pick-up stage runs the ticket's coding role."""
    stage = (wf or default_workflow()).get(t.status)
    if stage is None or stage.id == END or stage.kind == "human":
        return None
    if stage.kind == "agent":
        first = stage.roles[0] if stage.roles else None
        if first is None and stage.tool == "command":
            return "command"  # a shell-command stage has no role prompt
        if first in CODING_ROLES:
            return t.role if t.role in CODING_ROLES else first
        return first
    return t.role if t.role in CODING_ROLES else "programmer"


def _child_priority(meta: dict, parent: Ticket) -> tuple[int, str | None]:
    """Priority of a split child: the parent's, unless the planner gives a `priority_reason` (then its 1-5 value).

    Returns (priority, log line or None). Without a valid reason the planner's `priority` is ignored.
    """
    reason = str(meta.get("priority_reason") or "").strip()
    try:
        value = int(meta.get("priority"))
    except (TypeError, ValueError):
        value = 0
    if reason and 1 <= value <= 5:
        return value, f"planner: priority {value} (parent P{parent.priority}): {reason}"
    return parent.priority, None


def _coding_complexity(role: str, complexity: str | None) -> str | None:
    """Planner-set complexity for a coding ticket: `large` is for planning only, so it is stored as `medium`."""
    return "medium" if role in CODING_ROLES and complexity == "large" else complexity


def _brain_areas(raw: Any) -> list[str]:
    """Area names (without `Map - `) from planner output; anything that is not a valid note name is dropped."""
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list):
        return []
    names = [str(a).strip() for a in raw if isinstance(a, (str, int))]
    return list(dict.fromkeys(n for n in names if brain_mod.valid_name(brain_mod.area_note(n))))


RISKS = ("normal", "sensitive")


class Engine:
    def __init__(self, cfg: Config, runner=None, budget=None, notifier=None, store: Store | None = None,
                 bot=None):
        self.cfg = cfg
        self.global_free: Callable[[], float] | None = None  # set by the Supervisor: slots left across projects
        # set by the Supervisor on engines sharing its subscription budget: agents running across all projects
        self.running_total: Callable[[], int] | None = None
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

    # ------------------------------------------------------------ issue mirror (T-224)
    def _get_mirror(self):
        """The Mirror when issues.mode is mirror and a provider and token exist, else None. Never raises."""
        cfg = self.cfg.issues
        if cfg.mode != "mirror":
            if self.mirror is not None:
                self.mirror = None
            self._mirror_off = False
            return None
        if self.mirror is not None:
            return self.mirror
        if self._mirror_off:
            return None
        try:
            from koi.issues import mirror as mirror_mod, providers

            provider = self.issue_provider
            if provider is None:
                remote = gitops.git("remote", "get-url", self.cfg.git.remote, cwd=self.cfg.repo, check=False)
                found = providers.detect(remote, cfg.provider or None, cfg.base_url or None)
                token = self.cfg.secret(providers.token_env(found[0])) if found else None
                if not found or not token:
                    self._mirror_off = True
                    self.store.event("issues", "issues: no token/provider (issues.mode is mirror but "
                                     + ("no provider detected from the git remote" if not found
                                        else f"{providers.token_env(found[0])} is not set") + "); mirror stays off")
                    return None
                provider = providers.make(found[0], found[1], found[2], token)
            self.mirror = mirror_mod.Mirror(self.store, provider, cfg.label_prefix)
        except Exception as e:  # noqa: BLE001
            self._mirror_off = True
            try:
                self.store.event("issues", f"issues: mirror could not start: {type(e).__name__}")
            except Exception:  # noqa: BLE001
                pass
            return None
        return self.mirror

    def _mirror_notify(self, ticket_id: str, *events: str) -> None:
        """Mark a ticket dirty when one of `events` is enabled in issues.events. Never raises."""
        try:
            if self.cfg.issues.mode != "mirror" or not set(events) & set(self.cfg.issues.events):
                return
            m = self._get_mirror()
            if m is not None:
                m.notify(ticket_id)
        except Exception:  # noqa: BLE001
            pass

    def _board_changed(self, kind: str, t, changes: dict) -> None:
        if self.cfg.issues.mode != "mirror":
            return
        if kind == "created":
            self._mirror_notify(t.id, "created")
            return
        events = []
        if "status" in changes:
            events.append("status")
            if changes["status"] == "needs_human":
                events.append("needs_human")
        if changes.get("log") == "merged" or changes.get("merged"):
            events.append("merged")
        if changes.get("released"):
            events.append("released")
        if events:
            self._mirror_notify(t.id, *events)

    def _mirror_flush(self) -> None:
        try:
            m = self._get_mirror()
            if m is not None:
                m.flush(self.board.tickets(), extras=lambda t: {k: t.meta[k] for k in ("branch", "pr")
                                                                 if t.meta.get(k)})
        except Exception:  # noqa: BLE001
            pass

    def _defaults_notice(self) -> None:
        """Once per project: say that sweeps and the solo lane are now on by default (an event only; no ticket changes)."""
        if self.store.get("defaults_notice_t254"):
            return
        try:
            _, raw = config_mod.layers(self.cfg.name)
        except Exception:
            raw = {}
        self.store.set("defaults_notice_t254", "1")
        if isinstance(raw.get("sweep"), dict) and "enabled" in raw["sweep"]:
            return
        if isinstance(raw.get("lane"), dict) and "solo" in raw["lane"]:
            return
        self.store.event("defaults", "test sweeps and the solo lane are now on by default; turn them off with "
                         "`sweep.enabled: false` and `lane.solo: false` in koi.yaml")

    def build_digest(self, now: dt.datetime | None = None):
        from koi import digest
        from koi.cli import _digest_usage
        try:
            usage = _digest_usage()
        except Exception:
            usage = None
        return digest.build(self.cfg, self.store, self.board, now=now, usage=usage)

    def send_digest(self, now: dt.datetime | None = None) -> None:
        """Push the digest (event + Telegram) and make now the start of the next one. Never raises."""
        try:
            from koi import digest
            now = now or dt.datetime.now(dt.timezone.utc)
            t0 = time.monotonic()
            self.notify(digest.render(self.build_digest(now)), kind="digest")
            self.store.set("digest_last", now.astimezone(dt.timezone.utc).isoformat())
            routines.report(self, "daily_digest", True, "digest sent", time.monotonic() - t0)
        except Exception as e:
            self.store.event("digest_failed", f"digest failed: {type(e).__name__}")
            routines.report(self, "daily_digest", False, f"digest failed: {type(e).__name__}")

    def maybe_daily_digest(self, now: dt.datetime | None = None) -> None:
        """Once a day after DIGEST_HOUR (local), at most every 20 h, only when something happened."""
        try:
            now = now or dt.datetime.now(dt.timezone.utc)
            if now.astimezone().hour < DIGEST_HOUR:
                return
            last = self.store.get("digest_last")
            if last and now - dt.datetime.fromisoformat(last) < dt.timedelta(hours=DIGEST_EVERY_H):
                return
            d = self.build_digest(now)
            if d.merged or d.cost > 0 or d.needs_you:
                self.send_digest(now)
        except Exception as e:
            self.store.event("digest_failed", f"digest failed: {type(e).__name__}")
            routines.report(self, "daily_digest", False, f"digest failed: {type(e).__name__}")

    def _weekly_overhead_safe(self) -> None:
        """Every tick (paused or not, merges or not); a failure must never break the tick."""
        if not self.cfg.brain.enabled:
            return
        try:
            self.weekly_overhead(dt.datetime.now(dt.timezone.utc))
        except Exception as e:
            self.store.event("overhead_weekly_failed", f"weekly overhead failed: {type(e).__name__}")
            routines.report(self, "weekly_overhead", False, f"failed: {type(e).__name__}")

    def weekly_overhead(self, now: dt.datetime) -> bool:
        """Once per 7 days append one overhead line (no AI) to the brain Log. True when written."""
        last = self.store.get("overhead_weekly_at")
        if last and now - dt.datetime.fromisoformat(last) < dt.timedelta(days=7):
            return False
        since = (now - dt.timedelta(days=7)).isoformat()
        line = overhead.weekly_line(overhead.report(self.store, self.board, since, repo=self.cfg.repo))
        if line:
            brain_mod.record_note(self.cfg.brain_dir, line, now.date().isoformat())
        self.store.set("overhead_weekly_at", now.isoformat())  # after the write: a failed write retries
        routines.report(self, "weekly_overhead", True, "overhead line written" if line else "nothing to report")
        return bool(line)

    def brain_housekeeping(self, force: bool = False) -> dict[str, Any] | None:
        """AI-free brain upkeep: fix and check the map notes, refresh the code skeleton, write the attention
        file. Throttled (10 min, same HEAD skipped unless `force`). Never raises, never touches tickets."""
        if not self.cfg.brain.enabled:
            return None
        try:
            now = dt.datetime.now(dt.timezone.utc)
            if not force:
                last = self.store.get("brain_maint_at")
                if last and (now - dt.datetime.fromisoformat(last)).total_seconds() < 600:
                    return None
            # Weekly line first: an idle project (same HEAD) must still get it. Cheap: a stored marker.
            self.weekly_overhead(now)
            head = gitops.git("rev-parse", "HEAD", cwd=self.cfg.repo, check=False).strip()
            if not force and head and head == self.store.get("brain_maint_sha"):
                return None
            self.store.set("brain_maint_at", now.isoformat())
            t0 = time.monotonic()
            day = now.date().isoformat()
            bdir = self.cfg.brain_dir
            fixed: list[str] = []
            lines: list[str] = []
            if bdir.is_dir():
                fixed = brainmaint.fix(bdir, self.cfg.repo, day)
                lines = brainmaint.attention(
                    brainmaint.check(bdir, self.cfg.repo, self.cfg.brain.max_note_lines), bdir)
            written: list[str] = []
            if self.cfg.brain.skeleton:
                written = skeleton.refresh(self.cfg.repo, self.cfg.dir / "skeleton", day)
            brainmaint.write_attention(self.cfg.dir / "brain-attention.md", lines)
            self.store.set("brain_maint_sha", head)
            self.store.event("brain_maint", f"fixed {len(fixed)}, attention {len(lines)}, "
                                            f"skeleton rewritten {len(written)}")
            routines.report(self, "brain_upkeep", True, f"fixed {len(fixed)}, attention {len(lines)}, "
                                                         f"skeleton rewritten {len(written)}", time.monotonic() - t0)
            return {"fixed": fixed, "attention": lines, "skeleton": written}
        except Exception as e:  # housekeeping is a bonus, never a failure
            try:
                self.store.event("brain_error", f"brain housekeeping failed: {e}")
                routines.report(self, "brain_upkeep", False, f"brain housekeeping failed: {e}")
            except Exception:
                pass
            return None

    def _write_stage_context(self, t: Ticket, ctx: Path, repo: Path, base: str, tool: str) -> tuple[bool, bool]:
        """Write ctx/stages.md and ctx/skeleton.md (no AI, capped); returns which were written."""
        if tool == "command":
            return False, False
        has_stages = has_code = False
        try:
            text = stagectx.stage_summary(self.board.handoffs(t.id))
            if text:
                (ctx / "stages.md").write_text(text)
                has_stages = True
            touches = t.meta.get("touches")
            files = [str(x) for x in touches] if isinstance(touches, list) else []
            if not files:
                try:
                    files = gitops.git("diff", "--name-only", f"{base}...HEAD", cwd=repo, check=False).splitlines()
                except Exception:
                    files = []
            text = stagectx.skeleton(repo, files)
            if text:
                (ctx / "skeleton.md").write_text(text)
                has_code = True
        except Exception as e:  # context is a bonus, never stops a run
            self.store.event("stage_context_error", f"could not write stage context: {e}", t.id)
        return has_stages, has_code

    def _copy_skeleton(self, t: Ticket, ctx: Path) -> int:
        """Copy the skeleton files of the ticket's brain areas into ctx/skeleton/; returns bytes copied."""
        areas = t.meta.get("brain_areas") or []
        src = self.cfg.dir / "skeleton"
        if not (self.cfg.brain.skeleton and isinstance(areas, list) and areas and src.is_dir()):
            return 0
        wanted = {str(a).strip().lower() for a in areas}
        total = 0
        for f in sorted(src.glob("*.md")):
            size = f.stat().st_size
            if f.stem.lower() in wanted and total + size <= self.cfg.brain.max_context_bytes:
                (ctx / "skeleton").mkdir(exist_ok=True)
                shutil.copy(f, ctx / "skeleton" / f.name)
                total += size
        return total

    # ------------------------------------------------------------- idle work
    def _idle_work(self) -> None:
        """Work that costs no AI tokens and runs only while paused with no agent active: idea scan, test sweeps."""
        if not self.is_paused() or self.store.active_runs():
            return
        self._scan_health()
        self._scan_ideas()
        if not self.cfg.sweep.enabled:
            return
        try:
            self._sweeps()
        except Exception as e:  # idle work must never stop the loop
            self.store.event("sweep_error", f"sweep failed: {e}")
            routines.report(self, "test_sweep", False, f"sweep failed: {e}")

    def _scan_outcomes(self) -> None:
        """Every tick, paused or not: refresh the routine-outcome alerts (T-305) in the stored health scan so
        `koi status` and the dashboard show "full check not running: <why>" without waiting for the paused-only
        doctor scan. Store reads only (no doctor, no docker). Doctor alerts already stored are kept. A new alert
        files a koi-repo ticket. Never raises."""
        try:
            limit = max(1, int(getattr(self.cfg.auto_ideas, "outcome_streak", 3)))
            fresh = autoideas.outcome_alerts(self.store, limit)
            cached = autoideas.cached_alerts(self.store)
            old = [a for a in cached if str(a.get("key", "")).startswith("outcome:")]
            if fresh == old:
                return
            keep = [a for a in cached if not str(a.get("key", "")).startswith("outcome:")]
            self.store.set(autoideas.HEALTH_KEY, json.dumps(keep + fresh))
            known = {a.get("key") for a in old}
            if self.cfg.auto_ideas.enabled and autoideas.is_koi_project(self.cfg):
                for a in fresh:
                    if a["key"] not in known:
                        self.file_idea(autoideas.health_finding(a))
        except Exception as e:
            self.store.event("idea_error", f"outcome scan failed: {e}")

    def _scan_health(self) -> None:
        """koi's own problems (doctor checks) become alerts, stored for `koi status` and the dashboard, at most
        once an hour. Only the koi project's own repo gets tickets for them (T-267). Never raises."""
        try:
            now = dt.datetime.now(dt.timezone.utc)
            last = self.store.get("health_scan_t")
            if last and (now - dt.datetime.fromisoformat(last)).total_seconds() < autoideas.SCAN_INTERVAL_S:
                return
            self.store.set("health_scan_t", now.isoformat())
            alerts = autoideas.health_alerts(self.cfg)
            alerts += autoideas.outcome_alerts(self.store, getattr(self.cfg.auto_ideas, "outcome_streak", 3))
            self.store.set(autoideas.HEALTH_KEY, json.dumps(alerts))
            if alerts and self.cfg.auto_ideas.enabled and autoideas.is_koi_project(self.cfg):
                for a in alerts:
                    self.file_idea(autoideas.health_finding(a))
        except Exception as e:
            self.store.event("idea_error", f"health scan failed: {e}")

    def _scan_ideas(self) -> None:
        """File ideas from the project's own signals (brain warnings, stuck tickets, expensive runs, conflict
        hot spots), at most once an hour. Pure code; never raises."""
        if not self.cfg.auto_ideas.enabled:
            return
        now = dt.datetime.now(dt.timezone.utc)
        try:
            last = self.store.get("ideas_scan_t")
            if last and (now - dt.datetime.fromisoformat(last)).total_seconds() < autoideas.SCAN_INTERVAL_S:
                return
            self.store.set("ideas_scan_t", now.isoformat())
            tickets = self.board.tickets()
            findings: list[autoideas.Finding] = []
            for name, fn in (("brain", lambda: self._brain_signals(now)),
                             ("stuck", lambda: autoideas.stuck_findings(tickets, dt.datetime.now())),
                             ("overhead", lambda: self._overhead_signals(tickets)),
                             ("conflicts", self._conflict_signals)):
                try:
                    findings += fn()
                except Exception as e:  # one broken source must not hide the others
                    self.store.event("idea_error", f"{name} scan failed: {e}")
            for f in findings:
                self.file_idea(f)
        except Exception as e:
            self.store.event("idea_error", f"idea scan failed: {e}")

    def _brain_signals(self, now: dt.datetime) -> list[autoideas.Finding]:
        bd, limit = self.cfg.brain_dir, self.cfg.brain.max_note_lines
        oversize = [f.stem for f in sorted(bd.glob("*.md")) if f.name not in brain_mod.APPEND_ONLY
                    and brain_mod.size_warning(f.read_text(), limit)] if bd.is_dir() else []
        pend = self.cfg.brain_pending_dir
        stale = []
        if pend.is_dir():
            for d in sorted(pend.iterdir()):
                days = int((now.timestamp() - d.stat().st_mtime) // 86400)
                if d.is_dir() and days > autoideas.STUCK_DAYS:
                    stale.append((d.name, days))
        return autoideas.brain_findings(oversize, brain_mod.broken_links(bd), stale)

    def _overhead_signals(self, tickets: list) -> list[autoideas.Finding]:
        since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=14)).isoformat()
        rows = self.store.db.execute("SELECT id, ticket_id, role, cost_usd FROM runs WHERE status != 'running' "
                                     "AND started_at >= ?", (since,)).fetchall()
        runs = [{"id": r[0], "ticket_id": r[1], "role": r[2], "cost": r[3]} for r in rows]
        return autoideas.overhead_findings(runs, tickets)

    def _conflict_signals(self) -> list[autoideas.Finding]:
        """Conflict files of the last CONFLICT_DAYS days. A file whose refactor idea is done only counts
        conflicts recorded after that ticket was last updated, so a done idea is not filed again."""
        since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=autoideas.CONFLICT_DAYS)).isoformat()
        rows = self.store.db.execute("SELECT ts, message FROM events WHERE kind = 'conflict' AND ts >= ? "
                                     "AND message LIKE 'resolution=%files=%'", (since,)).fetchall()
        closed: dict[str, dt.datetime] = {}
        for t in self.board.tickets():
            if t.status == "done" and autoideas.is_autogenerated(t.title) and "idea-id: conflicts:hotspot:" in t.body:
                f = t.body.split("idea-id: conflicts:hotspot:", 1)[1].split("\n", 1)[0].strip()
                try:  # `updated` is local naive time (board.now_str); astimezone() reads it as local
                    closed[f] = dt.datetime.fromisoformat(str(t.meta.get("updated")).strip()).astimezone(dt.timezone.utc)
                except ValueError:
                    pass
        files = []
        for ts, m in rows:
            part = m.split(" files=", 1)[1].split(" ", 1)[0]
            when = dt.datetime.fromisoformat(ts)  # store.utcnow: aware UTC
            when = (when if when.tzinfo else when.replace(tzinfo=dt.timezone.utc)).replace(second=0, microsecond=0)
            files.append([x for x in part.split(",") if x and not (x in closed and when <= closed[x])])
        return autoideas.hotspot_findings(files)

    def _sweeps(self) -> None:
        g, sc = self.cfg.git, self.cfg.sweep
        command = g.verify_command
        if not command:
            from koi import detect
            command = detect.detect_verify(self.cfg.repo)
        if not command:
            if self.store.get("sweep_no_command") != "1":
                self.store.set("sweep_no_command", "1")
                self.store.event("sweep_skipped", "no test command (set git.verify_command): sweeps skipped")
                routines.report(self, "test_sweep", True, "skipped: no test command (set git.verify_command)")
            return
        self.store.set("sweep_no_command", None)
        if self._sweep_jobs:  # queued, running, or finished but not yet recorded by poll_background
            return
        for branch in dict.fromkeys([g.work_branch, g.release_branch]):
            if not self.is_paused() or self.store.active_runs():
                return
            ref = gitops.base_ref(self.cfg.repo, g.remote, branch)
            if not gitops.ref_exists(self.cfg.repo, ref):
                continue
            sha = gitops.git("rev-parse", ref, cwd=self.cfg.repo)
            last = (self.store.recent_sweeps(branch, 1) or [None])[0]
            err_key = f"sweep_error_ts:{branch}"
            # within interval_h: skip the sha swept last, and back off after a failed attempt;
            # a new commit on the branch is swept right away
            stamps = [x for x in (last["ts"] if last and last["sha"] == sha else None,
                                  self.store.get(err_key)) if x]
            if stamps:
                age = dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(max(stamps))
                if age < dt.timedelta(hours=sc.interval_h):
                    continue
            # one sweep at a time across branches: the heavy part runs in the background pool
            key = f"sweep:{branch}"
            self._sweep_jobs[key] = (sha, command, branch)
            if self.background.submit(key, lambda: self._sweep_worker(ref, branch, command),
                                      label=f"sweep {branch}"):
                return
            self._sweep_jobs.pop(key, None)

    def _sweep_worker(self, ref: str, branch: str, command: str) -> Any:
        """Background thread: check out the tip, run the tests, clean up. Never touches Board or Store."""
        ws = self.cfg.runs_dir / f"sweep-{branch.replace('/', '_')}"
        shutil.rmtree(ws, ignore_errors=True)
        try:
            gitops.prepare_workspace(self.cfg.repo, ws, ref, None)
            return sweep_mod.sweep(self.runner, ws, command, self.cfg.git.verify_timeout_min * 60,
                                   self.cfg.sweep.reruns)
        finally:
            shutil.rmtree(ws, ignore_errors=True)

    def _finish_sweep(self, fin: Any) -> None:
        """Engine thread: record a finished sweep job (also when paused state changed meanwhile)."""
        sha, command, branch = self._sweep_jobs.pop(fin.key, (None, None, fin.key.split(":", 1)[1]))
        if fin.error is not None:
            self.store.set(f"sweep_error_ts:{branch}", dt.datetime.now(dt.timezone.utc).isoformat())
            self.store.event("sweep_error", f"sweep failed: {fin.error}")
            routines.report(self, "test_sweep", False, f"{branch}: sweep failed: {str(fin.error)[:200]}")
            return
        res = fin.result
        try:
            self.store.add_sweep(branch, sha, res.ok, res.failing, res.flaky, res.duration_s, command)
            self.store.event("sweep", f"{branch}@{sha[:8]}: {'ok' if res.ok else 'failing'}"
                                      f" ({len(res.failing)} failing, {len(res.flaky)} flaky)")
            routines.report(self, "test_sweep", True, f"{branch}: {'ok' if res.ok else 'failing'} "
                            f"({len(res.failing)} failing, {len(res.flaky)} flaky)", res.duration_s)
            self._sweep_tickets(branch, res)
        except Exception as e:  # recording must never stop the loop
            self.store.event("sweep_error", f"sweep failed: {e}")

    def suppressed(self, key: str) -> bool:
        """A dropped idea (store key `idea_suppressed:<key>`; the writer comes with the drop feature)."""
        return bool(self.store.get(f"idea_suppressed:{key}"))

    def file_idea(self, f: autoideas.Finding) -> Ticket | None:
        """File one `koi-autogenerated: ` ticket for a finding (pure code). No-op when off, duplicate,
        suppressed or over a cap. Never raises."""
        try:
            tickets = self.board.tickets()
            sup = any(self.suppressed(k) for k in f.all_keys())
            action, other = autoideas.decide(self.cfg, f, tickets, dt.date.today().isoformat(), sup)
            if action == "off":
                return None
            if action == "dedupe":
                self.board.update(other.id, log=f"koi saw this again ({f.source}): {f.key}")
                return None
            if action != "file":
                self.store.event("idea_skipped", f"{action}: {f.key}")
                return None
            prio, reason = autoideas.priority(f)
            t = self.board.create(autoideas.title_of(f), autoideas.body_of(f, reason, other.id if other else None),
                                  kind=f.kind, priority=prio, requested_by="koi")
            self.store.event("idea_filed", f"{f.key}: priority {prio} ({reason})", t.id)
            return t
        except Exception:
            try:
                self.store.event("idea_error", f"could not file {f.key}: {traceback.format_exc(limit=2)}")
            except Exception:
                pass
            return None

    def _sweep_tickets(self, branch: str, res: Any) -> None:
        open_ = [t for t in self.board.tickets() if t.status != "done"]
        if res.failing:
            # ticket only the failing tests no open ticket already carries (partial overlap files the rest)
            carried = set().union(*(autoideas.idea_ids(t.body) for t in open_)) if open_ else set()
            fresh = [(i, sweep_mod.fingerprint(branch, i)) for i in res.failing]
            fresh = [(i, fp) for i, fp in fresh if fp not in carried]
            if fresh:
                detail = ("Failing tests:\n" + "\n".join(f"- `{i}`" for i, _ in fresh)
                          + f"\n\nOutput tail:\n```\n{res.output_tail[-1500:]}\n```")
                t = self.file_idea(autoideas.Finding(
                    source="sweep", key=fresh[0][1], keys=tuple(fp for _, fp in fresh),
                    title=f"Fix failing tests on {branch}",
                    why=f"The tests fail on `{branch}` (found by a test sweep, `{res.command}`).",
                    where=branch, kind="bug", severity="failing_test", detail=detail))
                if t:
                    self.notify(f"sweep: tests fail on {branch}; created {t.id}", t.id, kind="sweep")
        if res.flaky:
            existing = next((t for t in open_ if t.title in (autoideas.PREFIX + "Stabilize flaky tests",
                                                             "Stabilize flaky tests")), None)
            if existing:
                if not self.cfg.auto_ideas.enabled:
                    return  # auto_ideas off: file nothing, not even an extension of an open ticket
                new = [i for i in res.flaky if f"- `{i}`" not in existing.body]
                if new:
                    add = "".join(f"- `{i}`\n" for i in new)
                    head, sep, tail = existing.body.partition("\n## Log")
                    existing.body = head.rstrip("\n") + "\n" + add + (sep + tail if sep else "")
                    existing.path.write_text(existing.text())
                    self.board.update(existing.id, log=f"sweep on {branch}: new flaky tests: {', '.join(new)}")
            else:
                detail = "Flaky tests:\n" + "".join(f"- `{i}`\n" for i in res.flaky)
                t = self.file_idea(autoideas.Finding(
                    source="sweep", key="sweep:flaky", title="Stabilize flaky tests",
                    why="These tests failed and then passed on rerun (found by test sweeps). Make them deterministic.",
                    where=branch, kind="chore", severity="flaky", detail=detail))
                if t:
                    self.notify(f"sweep: flaky tests on {branch}; created {t.id}", t.id, kind="sweep")

    def run_idle_jobs(self) -> None:
        """Free housekeeping (koi.jobs) when nothing else is going on; never raises."""
        try:
            jobs.run_due(self)
        except Exception:
            self.notify(f"{self.cfg.name}: idle job error: {traceback.format_exc(limit=3)}", kind="error")

    def report_broken(self) -> None:
        """Tell the human once per broken ticket file (and again if it changes and is still broken)."""
        try:
            known = set(json.loads(self.store.get("broken_notified") or "[]"))
        except (json.JSONDecodeError, TypeError):
            known = set()
        current = {}
        for b in self.board.broken():
            try:
                mtime = b.path.stat().st_mtime_ns
            except OSError:
                mtime = 0
            current[f"{b.file}@{mtime}"] = b
        for key, b in current.items():
            if key not in known:
                self.notify(f"{b.describe()}. koi skips it until fixed: {b.HINT}.", kind="broken")
        if set(current) != known:
            self.store.set("broken_notified", json.dumps(sorted(current)))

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
            code_tier = tier + (nfail - docs) // step
            # docs-only bounces count too, but never lift the tier above medium
            docs_tier = min(tier + nfail // step, max(tier, TIERS.index("medium")))
            tier = min(max(code_tier, docs_tier) + extra, len(TIERS) - 1)
        kept = self._floor(t, role) if floor else None
        if kept is not None:
            tier = max(tier, kept)
        return tier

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
                last = t.meta.get("last_failure")
                if last:
                    why += f" (last: {last})"
                return m.model(TIERS[tier]), f"escalated to {m.model(TIERS[tier])}: {why}", True
            return (m.model(TIERS[tier]),
                    f"escalated to {m.model(TIERS[tier])}: kept floor after a re-plan (model-quality failures of this {role} stage)", True)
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

    def start_run(self, t: Ticket, role: str, tool_override: str | None = None) -> int:
        self._role_cfg(role)
        stage = self._stage(t)
        if tool_override:  # fallback run: not the stage's tool, no Claude gate, kept out of Claude's learning
            executors.get(tool_override)
            tool = tool_override
        else:
            tool = self._tool(stage)
        mcp_servers = [] if tool == "command" else mcp_mod.servers_for_stage(self.cfg.mcp.parsed(), stage)
        if mcp_servers and not getattr(executors.get(tool), "mcp", False):
            raise executors.McpUnsupportedError(f"MCP unsupported for tool {tool}: stage {stage.id} lists MCP "
                                                f"servers ({', '.join(s.name for s, _ in mcp_servers)}); "
                                                "use claude or codex for it, or remove `mcp:` from the stage")
        self._mirror_notify(t.id, "started")
        model, why_model, escalated = self._model_plan(t, role)
        if stage.model != "auto" and stage.model in TIERS:
            model, why_model, escalated = self.cfg.models.model(stage.model), f"fixed by stage {stage.id}", False
        run_id = self.store.add_run(t.id, role, model, complexity=self._complexity(t),
                                    risk=str(t.meta.get("risk") or "normal"), model_reason=why_model, tool=tool,
                                    fallback=bool(tool_override), escalated=escalated)
        self._decide("start", role, self._start_reason(t, role), t.id, {"run": run_id, "tool": tool})
        self._decide("model", model, why_model, t.id, {"role": role, "run": run_id})
        if tool_override:
            self.store.event("fallback", f"stage {stage.id} on {tool} (fallback: Claude paused)", t.id)
        workdir = self.cfg.runs_dir / f"{run_id:05d}-{t.id}-{role}"
        try:
            for sub in ("ctx/handoffs", "out/tickets", "out/brain", "home"):
                (workdir / sub).mkdir(parents=True, exist_ok=True)

            branch = None
            if role != "planner":
                branch = t.meta.get("branch") or f"koi/{t.id}-{t.path.stem.split('-', 2)[-1]}"[:60]
            base = self._base_ref(t)
            existing = t.meta.get("branch")
            author, tr = self._identity([t])
            if role == "planner" and existing and gitops.ref_exists(self.cfg.repo, f"refs/heads/{existing}"):
                gitops.prepare_workspace(self.cfg.repo, workdir / "repo", base, existing, tr, author)  # re-plan: see work so far
            else:
                gitops.prepare_workspace(self.cfg.repo, workdir / "repo", base, branch, tr, author)

            ctx = workdir / "ctx"
            shutil.copy(t.path, ctx / "ticket.md")
            handoffs = []
            for h in self.board.handoffs(t.id):
                shutil.copy(h, ctx / "handoffs" / h.name)
                handoffs.append(h.name)
            has_summary = self.board.summary_path.exists()
            if has_summary:
                shutil.copy(self.board.summary_path, ctx / "project-summary.md")
            has_diff = role == "reviewer"
            has_brain = False
            brain_in_context = False  # Brief.md was copied: the run had the brain (for `koi cost`)
            brain_missing = False
            has_staged = False  # this ticket's staged brain notes (not applied yet) were copied
            if self.cfg.brain.enabled:
                brain_missing = role == "planner" and not (self.cfg.brain_dir / "Brief.md").is_file()
                try:
                    areas = t.meta.get("brain_areas") or []
                    copied = brain_mod.assemble(self.cfg.brain_dir,
                                                [str(a) for a in areas] if isinstance(areas, list) else [],
                                                ctx / "brain", self.cfg.brain.max_context_bytes)
                    has_brain = True
                    brain_in_context = "Brief.md" in copied
                except Exception as e:  # a brain problem never stops a run
                    self.store.event("brain_error", f"could not assemble brain: {e}", t.id)
                try:
                    has_staged = bool(brain_mod.copy_staged(self.cfg.brain_pending_dir / t.id,
                                                            ctx / "brain-staged"))
                except Exception as e:  # a brain problem never stops a run
                    shutil.rmtree(ctx / "brain-staged", ignore_errors=True)  # no partial set
                    self.store.event("brain_error", f"could not copy staged brain notes: {e}", t.id)
            has_skeleton = has_attention = False
            if self.cfg.brain.enabled:
                try:
                    size = self._copy_skeleton(t, ctx)
                    has_skeleton = size > 0
                    if has_skeleton:
                        self.store.event("skeleton_context", f"{size} skeleton bytes in {role} run {run_id}", t.id)
                    att = self.cfg.dir / "brain-attention.md"
                    if att.is_file():
                        shutil.copy(att, ctx / "brain-attention.md")
                        has_attention = True
                except Exception as e:  # never stops a run
                    shutil.rmtree(ctx / "skeleton", ignore_errors=True)
                    self.store.event("brain_error", f"could not copy skeleton: {e}", t.id)
            has_stages, has_code_skeleton = self._write_stage_context(t, ctx, workdir / "repo", base, tool)
            if has_diff:
                (ctx / "diff.patch").write_text(gitops.diff(workdir / "repo"))

            run_skills: list = []
            if tool != "command":  # copy only the assigned skills; agents read them by path from ctx/skills/
                try:
                    run_skills = skills_mod.install(skills_mod.for_stage(self.cfg, stage, role), ctx / "skills")
                except OSError as e:  # never stops a run
                    shutil.rmtree(ctx / "skills", ignore_errors=True)
                    self.store.event("skills_error", f"could not copy skills: {e}", t.id)
            mcp_doc = mcp_rules = None
            secrets = [] if tool == "command" else \
                ["ANTHROPIC_API_KEY"] if self.cfg.billing.mode == "api" else ["CLAUDE_CODE_OAUTH_TOKEN"]
            if mcp_servers:  # exactly the stage's servers; names of their secrets only, never values
                allowed = self.cfg.mcp.parsed()
                mcp_doc = mcp_mod.build_config(allowed, stage)
                mcp_rules = mcp_mod.tool_rules(allowed, stage)
                secrets += [n for n in mcp_mod.secret_names(allowed, stage) if n not in secrets]
                (ctx / "mcp.json").write_text(json.dumps(mcp_doc, indent=2) + "\n")
            if stage.max_turns:  # an explicit stage cap is used verbatim
                max_turns, cap_why = stage.max_turns, "stage max_turns"
            else:
                try:
                    max_turns, cap_why = modelstats.turn_cap(self.store, role, self._complexity(t),
                                                             self.cfg.roles[role].max_turns, self.cfg.limits)
                except Exception as e:  # learning must never stop a run from starting
                    max_turns, cap_why = self.cfg.roles[role].max_turns, f"role cap ({e})"
            spec = RunSpec(
                run_id=run_id, ticket_id=t.id, role=role, model=model, workdir=workdir,
                mcp=mcp_doc, mcp_rules=mcp_rules,
                tools=stage.tools if stage.tools is not None else self.cfg.roles[role].tools,
                max_turns=max_turns, tool=tool,
                command=stage.command if tool == "command" else None,
                max_budget_usd=None if tool == "command" else self.budget.run_budget_usd(t.id),
                secret_env=secrets,
                env=self._agent_env(t.id, role, author),
            )
            root = self.runner.agent_root(spec)
            if tool != "command":
                (ctx / "system.md").write_text(prompts.system_prompt(
                    stage.roles if len(stage.roles) > 1 else role, self.cfg.roles_dir))
            browser = self._image_browser() if tool != "command" else None
            (ctx / "prompt.md").write_text("" if tool == "command" else
                prompts.user_prompt(role, t.id, root, handoffs, has_summary, branch, has_diff, has_brain,
                                    brain_missing, has_staged_brain=has_staged,
                                    has_skeleton=has_skeleton, has_attention=has_attention,
                                    has_stages=has_stages, has_code_skeleton=has_code_skeleton,
                                    max_turns=spec.max_turns, solo=role == "programmer" and self._solo(t),
                                    mcp_servers=[(s.name, s.description) for s, _ in mcp_servers],
                                    skills=[(s.name, s.description) for s in run_skills], browser=browser,
                                    followups=prompts.is_last_ai_stage(self.cfg.workflow, stage.id),
                                    continued=bool(t.meta.get("continuations")),
                                    rules_files=[n for n in ("AGENTS.md", "CONTRIBUTING.md", "CLAUDE.md")
                                                 if (workdir / "repo" / n).is_file()]))
            handle = self.runner.start(spec)
        except Exception as e:
            self.store.update_run(run_id, status="failed", ended_at=_now(),
                                  outcome="infra" if isinstance(e, runner_health.InfraError) else "start_failed",
                                  workdir=str(workdir))
            raise
        self.store.update_run(run_id, handle=handle, workdir=str(workdir), brain=int(brain_in_context))
        changes: dict[str, Any] = {}
        if stage.kind == "automatic" and stage.id != END:  # pick-up stage: the work starts, the ticket moves on
            changes["status"] = stage.on_pass
        if branch and not t.meta.get("branch"):
            changes["branch"] = branch
        self.board.update(t.id, log=f"{role}: started run {run_id} ({model})", **changes)
        self.store.event("run_started", f"{role} run {run_id} ({model}, {max_turns} turns: {cap_why})", t.id)
        return run_id

    def check_runs(self) -> None:
        timeout = dt.timedelta(minutes=self.cfg.limits.run_timeout_min)
        now = dt.datetime.now(dt.timezone.utc)
        for run in self.store.active_runs():
            workdir = Path(run["workdir"] or ".")
            state = self.runner.poll(run["handle"], workdir)
            if state.running:
                if now - dt.datetime.fromisoformat(run["started_at"]) > timeout:
                    self.runner.stop(run["handle"])
                    self.finish_run(run, timed_out=True)
                    self._integrate_pending(run["ticket_id"])
                continue
            # The wrapper script always writes out/exit_code when claude ends. No exit code and no
            # result means the run was killed from outside (reboot, docker stop): not the agent's fault.
            lost = runners_mod.read_exit_code(workdir) is None and not read_result(workdir / "out")
            self.finish_run(run, lost=lost)
            self._integrate_pending(run["ticket_id"])

    def _lost_too_often(self, tid: str, role: str) -> bool:
        streak = 0
        for r in self.store.runs(tid):
            if r["status"] == "running" or r["role"] != role:
                continue
            if r["outcome"] != "host_restart":
                break
            streak += 1
        return streak >= MAX_HOST_RESTARTS

    def finish_run(self, run, interrupted: bool = False, timed_out: bool = False, lost: bool = False) -> None:
        workdir = Path(run["workdir"])
        out, role, tid = workdir / "out", run["role"], run["ticket_id"]
        executor = executors.get(run["tool"])
        if not timed_out and not interrupted:
            try:  # the executor's own wrap-up (the command executor writes handoff.md and result.json)
                executor.finish(RunSpec(run_id=run["id"], ticket_id=tid, role=role, model=run["model"], workdir=workdir,
                                        tools=[], max_turns=0, tool=executor.name))
            except Exception as e:
                self.store.event("executor_error", f"{executor.name} finish failed: {e}", tid)
        stats = executor.parse_usage(workdir) or Usage()
        result = read_result(out)
        self.store.update_run(
            run["id"], ended_at=_now(), cost_usd=stats.cost_usd, input_tokens=stats.input_tokens,
            output_tokens=stats.output_tokens, cache_read_tokens=stats.cache_read_tokens,
            num_turns=stats.num_turns, session_id=stats.session_id,
            summary=str(result.get("summary") or stats.text)[:500],
        )
        try:
            t = self.board.get(tid)
        except KeyError:
            self.store.update_run(run["id"], status="failed", outcome="ticket_missing")
            self._cleanup(run)
            return
        except BrokenTicketError as e:
            # The ticket file was broken (e.g. hand-edited) while its agent ran. Without its header there
            # is no branch to harvest or status to move, so fail the run and tell the user once.
            self.store.update_run(run["id"], status="failed", outcome="ticket_broken")
            self.notify(f"{tid}: run {run['id']} ({role}) ended but the ticket file is broken: {e}. "
                        "Fix the file and `koi retry` it.", tid, kind="error")
            self._cleanup(run)
            return

        if role == "resolver":  # merge-conflict resolver: no branch, no handoff; the merge goes on
            try:
                self._finish_resolver(run, t, stats, result, interrupted, timed_out, lost)
            finally:
                self._cleanup(run)
            return

        # Keep any code the agent wrote, whatever happened.
        repo = workdir / "repo"
        branch = t.meta.get("branch")
        start_head = ""  # the branch tip this run started from (before its harvest), for the progress check
        if role in CODING_ROLES and branch and repo.exists():
            try:
                start_head = gitops.git("rev-parse", "--verify", "-q", f"refs/heads/{branch}",
                                        cwd=self.cfg.repo, check=False).strip() \
                    or gitops.git("rev-parse", "--verify", "-q", self._base_ref(t), cwd=self.cfg.repo, check=False).strip()
            except gitops.GitError:
                start_head = ""
            try:
                gitops.commit_leftovers(repo, f"{tid}: work in progress ({role}, run {run['id']})")
                gitops.harvest(self.cfg.repo, repo, branch)
            except gitops.GitError as e:
                self.notify(f"{tid}: could not save branch {branch}: {e}", tid, kind="error")

        handoff = out / "handoff.md"
        if handoff.exists() and handoff.read_text().strip():
            self.board.add_handoff(tid, role, handoff.read_text())

        if stats.api_error in ("no_credential", "authentication_failed", "invalid_credential") or (
                stats.is_error and "not logged in" in stats.text.lower()):
            self.store.update_run(run["id"], status="interrupted", outcome="no_credential")
            self.board.update(tid, log=f"{role}: run {run['id']} could not log in to Claude")
            self.store.set("paused", "1")
            need = "ANTHROPIC_API_KEY" if self.cfg.billing.mode == "api" else "CLAUDE_CODE_OAUTH_TOKEN (run `claude setup-token`)"
            self.notify(f"Agents can't log in to Claude. koi is paused. Add {need} to {paths.secrets_env()} "
                        f"(or {self.cfg.env_path} for this project only), "
                        "restart koi and run `koi resume`.", kind="error")
            self._cleanup(run)
            return

        if lost and not timed_out and not self._lost_too_often(tid, role):
            self.store.update_run(run["id"], status="interrupted", outcome="host_restart")
            self.board.update(tid, log=f"{role}: run {run['id']} interrupted (machine or container stopped)")
            self.store.event("run_interrupted", f"{role} run {run['id']}: machine or container stopped", tid)
            self.notify(f"{tid}: {role} run {run['id']} was interrupted (machine or container stopped); "
                        "it will restart.", tid, kind="interrupted", push=False)
            self._cleanup(run)
            return

        if lost and not timed_out:  # lost again and again: still the machine's fault, not the model's
            self.store.update_run(run["id"], status="failed", outcome="host_restart")
            self._infra_fail(t, role, f"run killed from outside {MAX_HOST_RESTARTS} times (machine or container stopped)")
            self._cleanup(run)
            return

        limit_hit = stats.is_error and (LIMIT_TEXT.search(stats.text) or LIMIT_TEXT.search(_tail(out / "stderr.log")))
        if interrupted or limit_hit:
            self.store.update_run(run["id"], status="interrupted", outcome="limit" if limit_hit else "stopped")
            self.board.update(tid, log=f"{role}: run {run['id']} interrupted ({'usage limit' if limit_hit else 'stopped'})")
            if limit_hit:
                gate = self.budget.gate(fresh=True)
                self._pause_for(f"usage limit hit ({gate.reason})", gate.resume_at)
            self._cleanup(run)
            return

        ok = not stats.is_error and result.get("status") == "success"
        out_of_turns = False
        if not ok and not timed_out and stats.subtype == "error_max_turns":
            out_of_turns = self._out_of_turns(t, role, run, stats, out, repo, handoff, start_head)
            if out_of_turns is True:
                self._cleanup(run)
                return
            # a reason: no progress, fall through to the normal failure path (keep the run's own result)
        if timed_out:
            outcome, reason = "timeout", f"timed out after {self.cfg.limits.run_timeout_min} min"
        elif not result:
            outcome, reason = "no_result", f"no result.json ({stats.subtype or 'no output'})"
        else:
            outcome, reason = str(result.get("status")), str(result.get("summary") or "")
        if out_of_turns:
            outcome, reason = "max_turns", str(out_of_turns)
        self.store.update_run(run["id"], status="finished" if ok else "failed", outcome=outcome)
        self.store.event("run_finished", f"{role} run {run['id']}: {outcome} (${stats.cost_usd:.2f})", tid)

        if t.meta.get("infra_failures"):
            self.board.update(t.id, infra_failures=0)
        self._record_human_actions(t, role, result)
        self._file_followups(run["id"], result)
        if result.get("status") == "needs_human":
            qs = result.get("questions") or []
            why = f"{role} has questions: " + "; ".join(map(str, qs)) if qs else f"{role} needs a decision"
            if role == "planner" or result.get("human_only"):
                self._needs_human(t, why)
            else:
                self._replan(t, why)
        elif not ok:
            self._fail(t, role, reason)
        else:
            if t.meta.get("continuations") or t.meta.get("stalled"):
                self.board.update(tid, continuations=0, stalled=0)  # a passing stage starts the next one fresh
            self.stage_brain(tid, out / "brain", role)
            stage = self._stage(t)
            if role in CODING_ROLES:
                self._after_coding(t, result, workdir)
            elif role == "planner":
                self._after_planner(t, result, workdir)
            elif role == "reviewer":
                self._after_reviewer(t, result, workdir)
            elif role == "tester":
                self._after_tester(t, result, workdir)
            else:
                self._after_custom(t, result, stage)
        self._cleanup(run)

    def _file_followups(self, run_id: int, result: dict) -> None:
        """File the run's `followups` as autogenerated ideas. Never changes the ticket, never fails the run."""
        try:
            for e in autoideas.normalize_followups(result.get("followups")):
                self.file_idea(autoideas.followup_finding(e, run_id))
        except Exception:
            pass

    def _record_human_actions(self, t: Ticket, role: str, result: dict) -> None:
        """Store the run's `human_actions`, log and notify each new one. Never fails the run."""
        try:
            new = human_actions.normalize(result.get("human_actions"), role)
            if not new:
                return
            allv, added, merged = human_actions.merge(self.board.get(t.id), new)
            if not added and not merged:
                return
            lines = [f"{role}: needs you: " + "; ".join(human_actions.describe(a) for a in added)] if added else []
            for a, r in merged:  # same as an open action: logged only, no notification and no new id
                lines.append(f"{a['id']} also needed by {r}" if r else f"{a['id']} now blocking")
                self.store.event("human_action_merged", lines[-1], t.id)
            self.board.update(t.id, human_actions=allv, log="; ".join(lines))
            for a in added:
                self.store.event("human_action", f"{a['id']} {a['what']}", t.id)
                text = f"{t.id} “{t.title}”: {role} needs you to do something{' (blocks done)' if a['blocking'] else ''}: {a['what']}"
                for label in ("why", "how"):
                    if a.get(label):
                        text += f"\n{label.capitalize()}: {a[label]}"
                self.notify(text, t.id, kind="human_action")
        except Exception as e:
            self.store.event("human_action_error", f"could not record human_actions: {e}", t.id)

    def _blocking_why(self, tid: str) -> str | None:
        try:
            b = human_actions.blocking_open(self.board.get(tid))
        except (KeyError, BrokenTicketError):
            return None
        return f"blocking human action open: {b[0].get('what', '')}" if b else None

    def _integrate_pending(self, tid: str) -> None:
        """A merge skipped this ticket while its agent ran: update its branch now. Never fails the run."""
        if tid not in json.loads(self.store.get("integrate_pending") or "[]"):
            return
        try:
            self.integrate_early(only=[tid], wait=False)
        except Exception as e:
            self.store.event("integrate_error", f"updating the branch after the run failed: {e}", tid)

    def stage_brain(self, tid: str, out_brain: Path, role: str = "") -> None:
        """Keep a successful run's brain notes until the ticket merges. Never fails the run."""
        if not self.cfg.brain.enabled:
            return
        try:
            staged, problems, unstaged = brain_mod.stage(
                out_brain, self.cfg.brain_pending_dir / tid, self.cfg.brain.max_note_lines,
                self.cfg.brain.append_only)
        except Exception as e:
            self.store.event("brain_error", f"could not stage brain notes: {e}", tid)
            return
        if staged:
            self.store.event("brain_staged", "brain notes staged: " + ", ".join(staged), tid)
        if unstaged:
            self.store.event("brain_unstaged", "brain notes un-staged: " + ", ".join(unstaged), tid)
        if problems:
            self.store.event("brain_rejected", "; ".join(problems)[:1000], tid)
        if not staged and not unstaged and role in CODING_ROLES:
            self.store.event("brain_not_updated", f"{role} run staged no brain notes", tid)

    def apply_brain(self, t: Ticket) -> None:
        """After a merge: apply the ticket's staged notes and log it. Never blocks the merge."""
        ops.apply_brain(self.cfg, self.store, t)
        self.brain_housekeeping()

    def _cleanup(self, run) -> None:
        self.runner.cleanup(run["handle"] or "")
        workdir = Path(run["workdir"] or "")
        for sub in ("repo", "home"):
            shutil.rmtree(workdir / sub, ignore_errors=True)

    # ------------------------------------------------------------ transitions
    def _after_planner(self, t: Ticket, result: dict, workdir: Path) -> None:
        out = workdir / "out"
        if (out / "project-summary.md").exists():
            shutil.copy(out / "project-summary.md", self.board.summary_path)
        new_files = sorted((out / "tickets").glob("*.md"))
        if new_files:
            created = self._import_tickets(t, new_files)
            self.board.update(t.id, status="split", attempts=0,
                              log=f"planner: split into {', '.join(created)}")
            reasons = [str(self.board.get(c).meta.get("split_reason") or "") for c in created]
            reasons = list(dict.fromkeys(r for r in reasons if r))  # children usually share one reason
            why = " / ".join(reasons) if reasons else "no reason given"
            self._decide("split", "split", why, t.id, {"children": created})
            self.notify(f"{t.id} “{t.title}” was split into {', '.join(created)}", t.id, kind="planned", push=False)
            return
        next_role = result.get("next_role") if result.get("next_role") in CODING_ROLES else "programmer"
        role = t.role if t.role in CODING_ROLES else next_role
        chain = _coding_roles(result.get("build_roles"))
        then_roles: list[str] = []
        if chain:
            role, then_roles = chain[0], chain[1:]
        complexity = result.get("complexity") if result.get("complexity") in TIERS else t.meta.get("complexity")
        complexity = _coding_complexity(role, complexity)
        status = self._after_plan_status(t)
        extra: dict[str, Any] = {}
        if result.get("risk") in RISKS:
            extra["risk"] = result["risk"]
        touches = result.get("touches")
        if isinstance(touches, list) and any(str(x).strip() for x in touches):
            extra["touches"] = [str(x).strip() for x in touches if str(x).strip()]
        areas = _brain_areas(result.get("brain_areas"))
        if areas:
            extra["brain_areas"] = areas
        kind = normalize_kind(result.get("kind"))
        if kind and self.board.get(t.id).kind != "bug":  # a human's `bug` is never downgraded
            extra["kind"] = kind
        if result.get("hotfix") is True and not self.board.get(t.id).meta.get("branch"):
            extra["hotfix"] = True  # a branch already cut from the work branch cannot switch lanes
        self._decide("split", "single", str(t.meta.get("split_reason") or "") or "single ticket", t.id)
        then_note = f" then {', '.join(then_roles)}" if then_roles else ""
        self.board.update(t.id, status=status, role=role, then_roles=then_roles, attempts=0, bounces=0, docs_bounces=0, conflicts=0,
                          complexity=complexity, **extra,
                          log=f"planner: plan ready for {role}{then_note} ({complexity or 'unrated'})")

    def _after_plan_status(self, t: Ticket) -> str:
        """Where a planned ticket goes: the planner stage's on_pass; a ticket with a branch skips the pick-up stage."""
        wf = self.cfg.workflow
        target = self._stage(t, "planner").on_pass
        nxt = wf.get(target)
        if t.meta.get("branch") and nxt is not None and nxt.kind == "automatic" and not nxt.roles and nxt.id != END:
            target = nxt.on_pass
        return target

    def _import_tickets(self, parent: Ticket, files: list[Path]) -> list[str]:
        mapping: dict[str, str] = {}
        pending: list[tuple[str, dict, str]] = []
        for f in files:
            meta, body = parse_ticket(f.read_text())
            key = f.stem.split("-", 1)[0]
            pending.append((key, meta, body))
        for key, meta, body in pending:
            role = meta.get("role") if meta.get("role") in CODING_ROLES else "programmer"
            complexity = meta.get("complexity") if meta.get("complexity") in TIERS else None
            complexity = _coding_complexity(role, complexity)
            raw = meta.get("touches") or []
            touches = [str(x).strip() for x in (raw if isinstance(raw, list) else [raw]) if str(x).strip()]
            extra = {"touches": touches} if touches else {}
            risk = meta.get("risk") if meta.get("risk") in RISKS else parent.meta.get("risk")
            if risk in RISKS:
                extra["risk"] = risk
            then_roles = _coding_roles(meta.get("then"))
            if then_roles:
                extra["then_roles"] = then_roles
            areas = _brain_areas(meta.get("brain_areas"))
            if areas:
                extra["brain_areas"] = areas
            kind = normalize_kind(meta.get("kind")) or parent.kind  # a part without its own kind inherits the parent's
            if parent.requested_by:
                extra["requested_by"] = parent.requested_by
            if meta.get("hotfix") is True or parent.hotfix:  # a split part of a hotfix stays a hotfix
                extra["hotfix"] = True
            prio, note = _child_priority(meta, parent)
            reason = " ".join(str(meta.get("split_reason") or "").split())[:300]
            if reason:
                extra["split_reason"] = reason
            nt = self.board.create(
                str(meta.get("title") or f"Part of {parent.id}"), body, status="planned", role=role,
                priority=prio, parent=parent.id,
                depends_on=list(parent.depends_on), complexity=complexity, kind=kind, **extra,
            )
            if note:
                self.board.update(nt.id, log=note)
            mapping[key] = nt.id
        for key, meta, _ in pending:
            deps = meta.get("depends_on") or []
            deps = deps if isinstance(deps, list) else [deps]
            mapped = [mapping.get(str(d).zfill(2), mapping.get(str(d))) for d in deps]
            extra = [d for d in mapped if d]
            if extra:
                nt = self.board.get(mapping[key])
                self.board.update(nt.id, depends_on=list(dict.fromkeys(nt.depends_on + extra)))
        ships: dict[str, list[str]] = {}
        for key, meta, _ in pending:  # file numbers -> new ids, symmetric (a ships with b = b ships with a)
            raw = meta.get("ships_with") or []
            for d in (raw if isinstance(raw, list) else [raw]):
                other = mapping.get(str(d).strip().zfill(2), mapping.get(str(d).strip()))
                if other and other != mapping[key]:
                    ships.setdefault(mapping[key], []).append(other)
                    ships.setdefault(other, []).append(mapping[key])
        for tid, partners in ships.items():
            # depends_on waits for `done`, which a partner only reaches together with this ticket: drop it
            deps = [d for d in self.board.get(tid).depends_on if d not in partners]
            self.board.update(tid, ships_with=sorted(set(partners)), depends_on=deps)
        return list(mapping.values())

    def _has_commits(self, repo: Path, t: Ticket) -> bool:
        try:
            base = self._base_ref(t)
            branch = t.meta.get("branch")  # harvested into the host repo just before
            return int(gitops.git("rev-list", "--count", f"{base}..refs/heads/{branch}", cwd=self.cfg.repo) or 0) > 0
        except gitops.GitError:
            return False

    def _out_of_turns(self, t: Ticket, role: str, run: dict, stats: Any, out: Path, repo: Path,
                      handoff: Path, start_head: str = "") -> bool | str:
        """A run ended with error_max_turns. True: continued (no failed attempt, same tier). A string: no
        progress too often, the reason for the normal failure path (`_fail`). Progress: new handoff text, or
        (coding roles) a branch head that moved since this run started (`start_head`, read before the harvest)."""
        tid = t.id
        text = handoff.read_text().strip() if handoff.exists() else ""
        digest = hashlib.sha1(text.encode()).hexdigest()[:12] if text else ""
        head = ""
        if role in CODING_ROLES and repo.exists():
            try:
                head = gitops.git("rev-parse", "HEAD", cwd=repo).strip()
            except gitops.GitError:
                head = ""
        progress = bool((digest and digest != t.meta.get("last_handoff_hash"))
                        or (head and start_head and head != start_head))
        stalled = 0 if progress else int(t.meta.get("stalled") or 0) + 1
        n = int(t.meta.get("continuations") or 0)
        if n >= MAX_CONTINUATIONS or stalled >= 2:
            self.board.update(tid, continuations=0, stalled=0)
            return f"out of turns {n + 1} times without progress" if stalled >= 2 else \
                f"out of turns {n + 1} times (limit {MAX_CONTINUATIONS} continuations)"
        if not text:
            try:
                tail = "\n".join(transcript.render(out / "stream.jsonl").splitlines()[-40:])
            except Exception:
                tail = ""
            self.board.add_handoff(tid, "coordinator", (
                f"# {tid} · coordinator\n## The previous {role} run ran out of turns and left no handoff\n"
                f"Check the branch and the earlier handoffs, then carry on. Last steps of its transcript:\n\n"
                f"```\n{tail}\n```\n"))
        self.store.update_run(run["id"], status="finished", outcome="max_turns_continue")
        self.store.event("run_finished", f"{role} run {run['id']}: max_turns_continue (${stats.cost_usd:.2f})", tid)
        self.board.update(tid, continuations=n + 1, stalled=stalled, last_handoff_hash=digest or t.meta.get("last_handoff_hash") or "",
                          log=f"{role}: run {run['id']} out of turns -> continued ({n + 1}/{MAX_CONTINUATIONS})")
        self._decide("continue", f"out of turns -> continued ({n + 1}/{MAX_CONTINUATIONS})",
                     f"{role} run {run['id']} used all its turns; same role and model run again", tid, {"role": role})
        return True

    def _after_coding(self, t: Ticket, result: dict, workdir: Path) -> None:
        if t.meta.get("continuations"):
            self.board.update(t.id, continuations=0)
        branch = t.meta.get("branch")
        if not branch or not gitops.ref_exists(self.cfg.repo, f"refs/heads/{branch}"):
            self._fail(t, t.role, "no branch with commits was produced")
            return
        base = self._base_ref(t)
        count = int(gitops.git("rev-list", "--count", f"{base}..refs/heads/{branch}", cwd=self.cfg.repo) or 0)
        if count == 0:
            self._fail(t, t.role, "finished without any commits")
            return
        rest = _coding_roles(t.meta.get("then_roles"))
        if rest:
            nxt = rest[0]
            self._decay_floor(t, t.role)
            self.board.update(t.id, status=t.status, role=nxt, then_roles=rest[1:], attempts=0,
                              log=f"{t.role}: {count} commit(s) on {branch}, {nxt} continues")
            return
        skip = self._solo_skip(t)
        if skip:
            self._decide("lane", "solo", f"small, normal-risk ticket on the solo lane: reviewer skipped "
                         f"(lane.solo_review={self.cfg.lane.solo_review})", t.id)
            self._pass(t, t.role, f"{t.role}: {count} commit(s) on {branch}, solo lane: no review", target=skip)
            return
        self._pass(t, t.role, f"{t.role}: {count} commit(s) on {branch}", to_label="to review")

    def _solo(self, t: Ticket) -> bool:
        """The ticket takes the solo lane: `lane.solo` is on, `complexity: small`, `risk: normal`, not a hotfix (no AI)."""
        return (bool(self.cfg.lane.solo) and t.meta.get("complexity") == "small" and not t.hotfix
                and str(t.meta.get("risk") or "normal") == "normal")

    def _solo_skip(self, t: Ticket) -> str | None:
        """The stage after the reviewer when a solo ticket skips it, else None."""
        if not self._solo(t) or self.cfg.lane.solo_review == "always":
            return None
        nxt = self.cfg.workflow.get(self._stage(t, t.role).on_pass)
        if nxt is None or nxt.kind != "agent" or nxt.roles != ["reviewer"]:
            return None
        return nxt.on_pass

    def _after_reviewer(self, t: Ticket, result: dict, workdir: Path) -> None:
        if result.get("verdict") == "approve":
            self._pass(t, "reviewer", "reviewer: approved")
        else:
            kind = "docs" if result.get("blocking_kind") == "docs" else "code"  # absent/invalid = code
            self._reject(t, "reviewer", "reviewer requested changes", kind=kind)

    def _after_tester(self, t: Ticket, result: dict, workdir: Path) -> None:
        if result.get("verdict") == "pass":
            if not self._start_check(t):
                self._pass(t, "tester", "tester: passed")
        else:
            self._judge(t.id, "reviewer", 0)  # the reviewer approved what the tester then rejected
            self._reject(t, "tester", "tests failed")

    # ------------------------------------------------- full check (no AI)
    def _check_command(self) -> str:
        g = self.cfg.git
        cmd = (g.check_command or "").strip()
        if not cmd:  # auto: CI parity when the repo has CI, else the verify command
            from koi.ci import detect_ci
            try:
                found = detect_ci(self.cfg.repo).found
            except Exception:  # noqa: BLE001
                found = False
            cmd = "koi ci-check" if found else (g.verify_command or "").strip()
        return "" if cmd.lower() == "off" else cmd  # "off": no check job, merge always verifies

    def _start_check(self, t: Ticket) -> bool:
        """After the tester passes: run the full suite once, in koi, on the branch tip (background pool, no agent
        slot). False when there is nothing to run (no command, no branch): the caller passes the ticket on."""
        cmd, branch, repo = self._check_command(), t.meta.get("branch"), self.cfg.repo
        if not cmd or not branch or not gitops.ref_exists(repo, f"refs/heads/{branch}"):
            return False
        sha = gitops.git("rev-parse", f"refs/heads/{branch}", cwd=repo)
        tree = gitops.git("rev-parse", f"refs/heads/{branch}^{{tree}}", cwd=repo)
        self.store.set(f"check:{t.id}", json.dumps({"sha": sha, "tree": tree, "cmd": cmd, "tries": 0, "after": 0}))
        self.board.update(t.id, log="tester passed; koi runs the full check")
        self._decide("check", "started", f"full check `{cmd}` runs in koi after the tester passed (no AI, no agent slot)",
                     t.id, {"sha": sha[:12], "tree": tree[:12]})
        self.store.event("check", f"started on {sha[:12]}", t.id)
        self.resume_checks()
        return True

    def resume_checks(self) -> None:
        """Submit the pending full checks that are not running (also after a restart). Idempotent.

        At most `limits.max_checks` run at once (the others wait their turn, no AI is spent): checks that share
        the machine slow each other down until they time out. Each gets the merge verify's CPUs
        (`limits.verify_cpus`), not an agent container's."""
        import time as _time
        if self._runner_gate_closed():
            return  # Docker is broken: no new check runs until the probe opens the gate
        from koi import detect
        cap = max(1, int(getattr(self.cfg.limits, "max_checks", 1) or 1))
        cpus = detect.verify_cpu_count(self.cfg.limits.verify_cpus)
        for t in self.board.tickets():
            raw = self.store.get(f"check:{t.id}")
            if not raw or t.id in self._checks:
                continue
            if len(self._checks) >= cap:
                break
            try:
                st = json.loads(raw)
            except ValueError:
                self.store.set(f"check:{t.id}", None)
                continue
            if t.status != "testing":
                self.store.set(f"check:{t.id}", None)
                continue
            if _time.time() < float(st.get("after") or 0):
                continue
            g, runner, repo = self.cfg.git, self.runner, self.cfg.repo
            branch, cmd = t.meta.get("branch"), st["cmd"]
            if cmd.split()[:2] == ["koi", "ci-check"] and "--cpus" not in cmd.split():
                cmd = f"{cmd} --cpus {cpus}"  # shared by the CI versions, which run side by side
            timeout = (g.check_timeout_min or g.verify_timeout_min) * 60
            ws = self.cfg.runs_dir / f"check-{t.id}"
            sha = st["sha"]

            def job(ws=ws, branch=branch, cmd=cmd, timeout=timeout, sha=sha, tid=t.id, cpus=cpus):
                shutil.rmtree(ws, ignore_errors=True)
                try:
                    gitops.prepare_workspace(repo, ws, gitops.base_ref(repo, g.remote, g.work_branch), branch)
                    gitops.git("checkout", "-q", "--detach", sha, cwd=ws)
                    return runner.run_command(ws, cmd, timeout, name=f"check-{tid}", cpus=cpus)
                finally:
                    shutil.rmtree(ws, ignore_errors=True)

            if self.background.submit(f"check:{t.id}", job, label="full check", ticket_id=t.id):
                self._checks.add(t.id)

    def _finish_check(self, fin) -> None:
        tid = fin.ticket_id
        self._checks.discard(tid)
        raw = self.store.get(f"check:{tid}")
        if not raw:
            return
        st = json.loads(raw)
        t = self.board.get(tid)
        branch = t.meta.get("branch")
        tip = ""
        if branch and gitops.ref_exists(self.cfg.repo, f"refs/heads/{branch}"):
            tip = gitops.git("rev-parse", f"refs/heads/{branch}", cwd=self.cfg.repo)
        if t.status != "testing" or tip != st["sha"]:
            self.store.set(f"check:{tid}", None)
            self.store.event("check_stale", "branch moved or ticket left testing while the check ran; discarded", tid)
            return
        code, output = (1, f"the check could not run: {fin.error}") if fin.error is not None else fin.result
        if self._infra_command(code, output, tid):  # Docker, not the ticket: keep the marker, retry after the gate opens
            import time as _time
            st["after"] = _time.time() + 60
            self.store.set(f"check:{tid}", json.dumps(st))
            self.store.event("check", "could not start (Docker); retrying after the gate opens", tid)
            return
        if code == 124:  # timed out: the machine was busy or the check is too slow, not failing tests; no AI
            st["tries"] = int(st.get("tries") or 0) + 1
            mins = self.cfg.git.check_timeout_min or self.cfg.git.verify_timeout_min
            if st["tries"] >= 3:
                self.store.set(f"check:{tid}", None)
                self._needs_human(t, f"the full check timed out 3 times (limit {mins} min, git.check_timeout_min): "
                                     "a test may hang, or the check needs more time or CPUs (limits.verify_cpus)")
                return
            import time as _time
            st["after"] = _time.time() + 60
            self.store.set(f"check:{tid}", json.dumps(st))
            self.store.event("check", f"timed out after {mins} min, retrying without AI ({st['tries']}/3)", tid)
            self._decide("check", "timeout", f"full check timed out ({mins} min); retried later, not sent to the "
                         "programmer (no AI)", tid, {"tries": st["tries"]})
            return
        if code == 3:  # install failed (e.g. no network): infrastructure, not the ticket's fault
            st["tries"] = int(st.get("tries") or 0) + 1
            if st["tries"] >= 3:
                self.store.set(f"check:{tid}", None)
                self._needs_human(t, "the full check could not install its dependencies 3 times (exit 3)")
                return
            import time as _time
            st["after"] = _time.time() + 300
            self.store.set(f"check:{tid}", json.dumps(st))
            self.store.event("check", f"install failed (exit 3), retrying later ({st['tries']}/3)", tid)
            return
        if code in (4, 127) and st["cmd"].startswith("koi ci-check"):
            # parity not verified (a CI runtime or `koi` is missing here): not the ticket's fault; the merge verifies
            self.store.set(f"check:{tid}", None)
            why = "a CI runtime is missing" if code == 4 else "the check runner (python -m koi.ci_parity) is missing"
            self.store.event("check", f"parity not verified (exit {code})", tid)
            self._decide("check", "unverified", f"CI parity not verified ({why}); merge will run verify", tid,
                         {"exit": code})
            routines.report(self, "full_check", False, f"CI parity not verified ({why})", kind="unverified")
            self._pass(t, "tester", f"tests passed; CI parity not verified ({why}); merge verifies")
            return
        self.store.set(f"check:{tid}", None)
        n = self.store.get("check_seq")
        n = int(n or 0) + 1
        self.store.set("check_seq", str(n))
        if code == 0:
            from koi.ci_parity import COVERS_PREFIX
            covers: list[str] = []
            for line in reversed(output.splitlines()):
                if line.startswith(COVERS_PREFIX):
                    try:
                        covers = [str(c) for c in json.loads(line[len(COVERS_PREFIX):])]
                    except ValueError:
                        pass
                    break
            rec = {"tree": st["tree"], "cmd": st["cmd"], "n": n}
            if covers:
                rec["covers"] = covers
            self.store.set(f"check_result:{tid}", json.dumps(rec))
            self.store.event("check", f"passed (check {n})", tid)
            routines.report(self, "full_check", True, f"passed (check {n})")
            self._decide("check", "passed", f"full check passed on tree {st['tree'][:12]} (koi check {n})", tid,
                         {"n": n, "tree": st["tree"][:12]})
            self._pass(t, "tester", f"full check passed (koi check {n})")
            return
        self.store.event("check", f"failed (exit {code})", tid)
        self._decide("check", "failed", f"full check failed (exit {code}); back to the programmer", tid, {"exit": code})
        self._judge(tid, "reviewer", 0)
        tail = "\n".join(output.splitlines()[-200:])[-6000:]
        self.board.add_handoff(tid, "coordinator", (
            f"# {tid} · coordinator\n## The full check failed after the tester passed\n"
            f"Command: `{st['cmd']}` (exit {code}), run by koi on the branch tip {st['sha'][:12]}.\n\n"
            f"```\n{tail}\n```\n\n## Next step\nFix the failures; run the related tests yourself first.\n"))
        self._reject(self.board.get(tid), "tester", "full check failed")

    def _after_custom(self, t: Ticket, result: dict, stage: Stage) -> None:
        """A run of a role without built-in result handling: `verdict` approve/pass (or none) passes, else fails."""
        verdict = str(result.get("verdict") or "pass").lower()
        who = stage.roles[0] if stage.roles else stage.id
        if stage.tool == "command":
            who = stage.id
        if verdict in ("approve", "pass"):
            self._pass(t, who, f"{who}: done")
        else:
            self._reject(t, who, f"{who} sent it back ({verdict})")

    def _decay_floor(self, t: Ticket, role: str) -> None:
        """A run of `role` succeeded: its kept floor steps one tier down (never stays on inertia, T-290)."""
        kept = self._floor(t, role)
        if kept is None:
            return
        floors = {k: v for k, v in dict(t.meta.get("min_tiers") or {}).items() if k != role}
        if kept - 1 > self._tier_index(t, role, failures=False, floor=False):
            floors[role] = TIERS[kept - 1]
        self.board.update(t.id, min_tiers=floors, min_tier="")

    def _pass(self, t: Ticket, role: str, log: str, to_label: str = "", target: str | None = None) -> None:
        """Move a ticket to its stage's `on_pass`. The end stage (with a branch) goes through the merge flow."""
        self._decay_floor(t, role)
        t = self.board.get(t.id)
        stage = self._stage(t, role)
        target = target or stage.on_pass
        extra: dict[str, Any] = {}
        if t.meta.get("loops"):
            extra["loops"] = {k: v for k, v in dict(t.meta["loops"]).items() if k != stage.id}
        if target == END and not t.meta.get("branch"):
            self.board.update(t.id, status=END, attempts=0, log=f"{log}, done", **extra)
            return
        ship = target == END or target == "ready_to_merge"
        target = "ready_to_merge" if ship else target
        self.board.update(t.id, status=target, attempts=0, log=f"{log}, {to_label}" if to_label and not ship else log, **extra)
        if not ship:
            return
        _, waiting = self.ship_state(self.board.get(t.id))
        if waiting:  # merged (or published) together when the last partner passes
            self.notify(f"{t.id} “{t.title}” passed and waits for {', '.join(waiting)}: they ship together",
                        t.id, kind="waiting", push=False)
            return
        if self.cfg.git.auto_merge:
            self.merge(self.board.get(t.id))
        else:
            self.publish(self.board.get(t.id))

    def _reject(self, t: Ticket, role: str, why: str, kind: str = "code") -> None:
        """A stage failed its check: follow `on_fail`. Back to a coding stage is a bounce (limit: limits.max_bounces,
        then re-plan); any other loop counts against the stage's `max_loops` (then needs_human)."""
        stage = self._stage(t, role)
        target = stage.on_fail
        if target == NEEDS_HUMAN:
            self._needs_human(t, why)
            return
        tstage = self.cfg.workflow.get(target)
        if tstage is not None and tstage.kind == "agent" and tstage.roles and tstage.roles[0] in CODING_ROLES:
            self._bounce(t, why, kind=kind, target=target)
            return
        loops = dict(t.meta.get("loops") or {})
        n = int(loops.get(stage.id) or 0) + 1
        loops[stage.id] = n
        if stage.max_loops and n > stage.max_loops:
            self.board.update(t.id, loops=loops, log=f"{why} ({n}x)")
            self._needs_human(self.board.get(t.id), f"{why}; looped {stage.max_loops}x through {stage.id}")
            return
        self.board.update(t.id, status=target, loops=loops, attempts=0, log=f"{why}, back to {target} ({n}/{stage.max_loops or 'unlimited'})")

    def _judge(self, tid: str, role: str | tuple[str, ...], q: int) -> None:
        """Record whether the latest run of `role` on a ticket was good (1) or bad (0). Never raises."""
        try:
            run = self.store.last_run(tid, role)
            if run is not None and run["status"] != "interrupted" and not str(run["outcome"] or "").startswith("max_turns"):
                self.store.set_quality(run["id"], q)
        except Exception as e:
            self.store.event("learning_error", f"could not record run quality: {e}", tid)

    def _judge_merged(self, tid: str) -> None:
        try:
            self.store.mark_good(tid)
        except Exception as e:
            self.store.event("learning_error", f"could not record run quality: {e}", tid)

    def _bounce(self, t: Ticket, why: str, kind: str = "code", target: str = "in_progress") -> None:
        self._clear_merge_ctx(t.id)
        self._judge(t.id, CODING_ROLES, 0)
        bounces = int(t.meta.get("bounces") or 0) + 1
        extra: dict = {}
        if kind == "docs":  # still a bounce, but it does not escalate the tier past medium
            extra["docs_bounces"] = int(t.meta.get("docs_bounces") or 0) + 1
            why = f"{why} (docs only)"
        if bounces >= self.cfg.limits.max_bounces:
            self.board.update(t.id, bounces=bounces, log=f"{why} ({bounces}x)", **extra)
            self._replan(self.board.get(t.id), f"{why}, {bounces} times in a row",
                         floor_role=t.role if t.role in CODING_ROLES else "programmer")
        else:
            self.board.update(t.id, status=target, bounces=bounces, attempts=0, **extra, log=f"{why}, back to the {t.role if t.role in CODING_ROLES else 'programmer'}")
            self._decide("retry", f"bounce {bounces}", why, t.id, {"kind": kind})

    def _conflict(self, t: Ticket, why: str, base_sha: str | None = None) -> None:
        """A merge conflict is not the programmer's fault: count it apart from bounces.

        With `base_sha`: if the base moved since the last counted conflict, the earlier rebase worked and the base
        simply raced ahead again. That is not counted (hard cap: 3x the retry limit, then needs_human)."""
        limit = self.cfg.limits.max_conflict_retries
        if base_sha:
            key = f"conflict_base:{t.id}"
            last = self.store.get(key)
            self.store.set(key, base_sha)
            role = t.role if t.role in CODING_ROLES else "programmer"
            if last and last != base_sha:
                rkey = f"conflict_races:{t.id}"
                races = int(self.store.get(rkey) or 0) + 1
                self.store.set(rkey, str(races))
                if races >= 3 * limit:
                    self.board.update(t.id, log=f"{why} (base moved {races}x)")
                    self._needs_human(self.board.get(t.id), f"{why}, the base branch moved {races} times in a row")
                else:
                    self.board.update(t.id, status="in_progress", attempts=0,
                                      log=f"{why}; base moved since the last rebase, not counted, back to the {role} to rebase")
                return
        n = int(self.board.get(t.id).meta.get("conflicts") or 0) + 1
        if n >= limit:
            self.board.update(t.id, conflicts=n, log=f"{why} ({n}x)")
            self._needs_human(self.board.get(t.id), f"{why}, {n} times in a row")
        else:
            self.board.update(t.id, status="in_progress", conflicts=n, attempts=0,
                              log=f"{why}, back to the {t.role if t.role in CODING_ROLES else 'programmer'} to rebase")

    def _infra_fail(self, t: Ticket, role: str, reason: str) -> None:
        """The agent never ran properly (Docker, start error, machine): no attempt, no judging, no escalation, no replan."""
        t = self.board.get(t.id)
        n = int(t.meta.get("infra_failures") or 0) + 1
        self.board.update(t.id, infra_failures=n, last_failure=f"infra: {reason}"[:200],
                          log=f"{role} could not run ({reason}); not counted as a failure ({n}/{MAX_INFRA_FAILURES})")
        self._decide("retry", "infra", f"{role} could not run ({reason}); not counted as a failure, model unchanged",
                     t.id, {"role": role, "infra_failures": n})
        if n >= MAX_INFRA_FAILURES:
            self._needs_human(self.board.get(t.id), f"could not start {n} times in a row (infrastructure, not the model): "
                              f"{reason}", return_to=t.status)

    def _fail(self, t: Ticket, role: str, reason: str) -> None:
        self._judge(t.id, role, 0)
        t = self.board.get(t.id)
        attempts = int(t.meta.get("attempts") or 0) + 1
        self.board.update(t.id, last_failure=str(reason)[:200])
        if attempts >= self.cfg.limits.max_attempts:
            self.board.update(t.id, attempts=attempts, log=f"{role} failed: {reason}")
            if role == "planner":
                self._needs_human(self.board.get(t.id), f"{role} failed {attempts} times; last: {reason}")
            else:
                self._replan(self.board.get(t.id), f"{role} failed {attempts} times; last: {reason}")
        else:
            self.board.update(t.id, attempts=attempts, log=f"{role} failed ({reason}); retrying")
            nxt = self.choose_model(self.board.get(t.id), role)[0]
            self._decide("retry", f"attempt {attempts + 1}", f"{role} failed: {reason}"
                         + (f" -> escalated to {nxt}" if nxt != self.model_for(t, role) else ""), t.id, {"role": role})

    @staticmethod
    def _quality_failure(why: str) -> bool:
        """Was a failure about the model's work (rejections, failed checks) and not about turns, time, usage, conflicts or docs?"""
        w = why.lower()
        return not any(x in w for x in ("out of turns", "timed out", "timeout", "stall", "usage", "rate limit",
                                        "conflict", "docs only", "no branch", "without any commits",
                                        "could not start:", "machine or container stopped"))

    def _replan(self, t: Ticket, why: str, floor_role: str | None = None) -> None:
        """Send a stuck ticket back to the planner (who decides as product owner) before involving a human."""
        self._judge(t.id, "planner", 0)
        replans = int(t.meta.get("replans") or 0)
        if replans >= self.cfg.limits.max_replans:
            self._needs_human(t, f"{why} (already re-planned {replans}x)", return_to=t.status)
            return
        self.board.add_handoff(t.id, "coordinator", (
            f"# {t.id} · coordinator\n## Why this ticket is back with the planner\n{why}\n\n"
            "## What the planner should do\n- Read every handoff, including reviewer and tester reports.\n"
            "- Answer any open questions yourself as the product owner. Choose the simplest reasonable option and "
            "write the decision down. Ask a human only for money, security, legal, privacy or irreversible or "
            "public actions (then set \"human_only\": true in result.json).\n"
            "- Write a corrected, more concrete plan. Split the ticket if it is too big. Work already on the "
            "branch is kept; say what to keep or undo.\n"))
        role = floor_role or (t.role if t.role in self.cfg.roles else "programmer")
        floors: dict = {}  # normal routing again, unless the failure was about model quality: then floor that role only
        if role != "planner" and self._quality_failure(why):
            floors = {k: v for k, v in dict(t.meta.get("min_tiers") or {}).items() if k != role}
            floors[role] = TIERS[self._tier_index(t, role)]
        self.board.update(t.id, status="backlog", attempts=0, bounces=0, docs_bounces=0, conflicts=0, continuations=0, stalled=0,
                          replans=replans + 1, infra_failures=0,
                          min_tiers=floors, min_tier="",
                          log=f"back to the planner: {why}")
        self.store.event("replan", why, t.id)
        self._decide("retry", "replan", why, t.id, {"replans": replans + 1})

    def _needs_human(self, t: Ticket, why: str, return_to: str | None = None) -> None:
        self.board.update(t.id, status="needs_human", return_to=return_to or t.status, log=f"needs human: {why}")
        self.notify(f"{t.id} “{t.title}” needs you: {why}\n→ koi retry {t.id} | koi show {t.id}", t.id,
                    kind="needs_human")
        self._decide("needs_human", "human", why, t.id, {"return_to": return_to or t.status})

    # ------------------------------------------------------------ ping-pong (T-308)
    def _pairs_state(self) -> dict:
        try:
            return json.loads(self.store.get("conflict_pairs") or "{}")
        except ValueError:
            return {}

    def _record_pair(self, tid: str, base_ids: list[str], files: list[str]) -> None:
        """A conflict of `tid` with the base-side tickets `base_ids` was resolved: count the pairs."""
        others = [b for b in base_ids if b != tid]
        if not others:
            return
        state = self._pairs_state()
        before = {(a, b) for a, b, _ in conflicts.pingpong(state)}
        for b in others:
            state = conflicts.record_pair(state, tid, b, files)
        self.store.set("conflict_pairs", json.dumps(state))
        for a, b, fl in conflicts.pingpong(state):
            if (a, b) not in before:
                self._decide("conflict", "pingpong", f"{a} and {b} conflicted twice on {', '.join(fl)}: they land "
                             "together or back-to-back, new work on those files waits", tid)

    def _pingpong_pairs(self) -> list[tuple[str, str, list[str]]]:
        """Flagged pairs; pairs with both members done or gone are cleared from the store."""
        state = self._pairs_state()
        if not state:
            return []
        open_ids = {t.id for t in self.board.tickets() if t.status != "done"}
        kept = conflicts.prune_pairs(state, open_ids)
        if kept != state:
            self.store.set("conflict_pairs", json.dumps(kept) if kept else None)
        return conflicts.pingpong(kept)

    # ------------------------------------------------------------ ship groups
    def ship_group(self, t: Ticket) -> tuple[list[Ticket], list[str]]:
        """The tickets that merge together with `t`: `ships_with` in both directions, transitively.

        Returns (members including `t`, ordered by depends_on then number; partner ids not on the board)."""
        tickets = {x.id: x for x in self.board.tickets()}
        tickets.setdefault(t.id, t)
        seen, missing, todo = {t.id}, set(), [t.id]
        implicit: dict[str, set[str]] = {}
        for a, b, _ in self._pingpong_pairs():  # ping-pong pairs ship together once both are ready (T-308)
            if all(i in tickets and tickets[i].status == "ready_to_merge" and tickets[i].meta.get("branch")
                   for i in (a, b)):
                implicit.setdefault(a, set()).add(b)
                implicit.setdefault(b, set()).add(a)
        while todo:
            cur = todo.pop()
            links = (set(tickets[cur].ships_with) | {x.id for x in tickets.values() if cur in x.ships_with}
                     | implicit.get(cur, set()))
            for pid in links - seen:
                seen.add(pid)
                if pid in tickets:
                    todo.append(pid)
                else:
                    missing.add(pid)
        left = sorted((tickets[i] for i in seen if i in tickets), key=lambda x: x.number)
        ordered: list[Ticket] = []
        while left:
            ids = {x.id for x in left}
            nxt = next((x for x in left if not ids & set(x.depends_on)), left[0])  # a cycle: by number
            ordered.append(nxt)
            left.remove(nxt)
        return ordered, sorted(missing)

    def ship_state(self, t: Ticket) -> tuple[list[Ticket], list[str]]:
        """(group members still to merge, partner ids to wait for). Partners already done count as shipped;
        a partner that is unknown, not ready_to_merge or has no branch is waited for. `t` itself is never
        in the waiting list (callers check its own branch)."""
        group, missing = self.ship_group(t)
        todo = [m for m in group if m.status != "done"]
        waiting = [m.id for m in todo if m.id != t.id and (
            m.status != "ready_to_merge" or not m.meta.get("branch")
            or not gitops.ref_exists(self.cfg.repo, f"refs/heads/{m.meta['branch']}"))]
        return todo, waiting + missing

    # ---------------------------------------------------------------- remote
    def publish(self, t: Ticket) -> None:
        todo, waiting = self.ship_state(t)
        if waiting:
            self.notify(f"{t.id} “{t.title}” passed and waits for {', '.join(waiting)}: they ship together",
                        t.id, kind="waiting", push=False)
            return
        for m in todo if len(todo) > 1 else [t]:
            self._publish_one(m, [x.id for x in todo if x.id != m.id] if len(todo) > 1 else [])

    def _publish_one(self, t: Ticket, partners: list[str]) -> None:
        branch = t.meta.get("branch")
        g = self.cfg.git
        link = f"branch {branch}"
        if g.push and branch and gitops.has_remote(self.cfg.repo, g.remote):
            try:
                gitops.push(self.cfg.repo, g.remote, branch)
                slug = gitops.github_slug(self.cfg.repo, g.remote)
                token = self.cfg.secret("GITHUB_TOKEN")
                if t.meta.get("pr"):
                    link = str(t.meta["pr"])  # already open: the push updated it
                elif slug and token and g.open_pr:
                    link = gitops.open_pr(slug, token, g.work_branch, branch, f"{t.id}: {t.title}",
                                          _pr_body(t, self.board))
                    self.board.update(t.id, pr=link, log=f"opened {link}")
                elif slug:
                    link = gitops.compare_url(slug, g.work_branch, branch)
            except gitops.GitError as e:
                self.notify(f"{t.id}: push failed: {e}", t.id, kind="error")
        together = f" (merge together with {', '.join(partners)}: they ship together)" if partners else ""
        self.notify(f"{t.id} “{t.title}” is ready to merge: {link}{together}", t.id, kind="ready_to_merge")

    def _hotfix_lane(self, t: Ticket) -> bool:
        """True when `t` takes the hotfix lane: `hotfix: true` and a separate work branch (with one branch there is
        nothing to bypass, so the ticket is a normal one)."""
        g = self.cfg.git
        return t.hotfix and g.work_branch != g.release_branch

    def _base_ref(self, t: Ticket) -> str:
        """The ref a ticket's branch starts from and is measured against: the release branch for the hotfix lane."""
        g = self.cfg.git
        return gitops.base_ref(self.cfg.repo, g.remote, gitops.branch_base(g, self._hotfix_lane(t)))

    def _identity(self, tickets, lead: str | None = None, release: bool = False) -> tuple[str | None, list[str]]:
        """(author "Name <email>" or None, `Co-authored-by` lines) for commits made for these tickets, per
        `git.commit_identity` (see `coauthor.commit_identity`). `lead` (the project human, for releases)
        authors instead of the first requester."""
        humans = list(tickets)
        g = self.cfg.git
        if lead and g.commit_identity == "human-author":
            humans.insert(0, lead)
        author, tr = coauthor.commit_identity(g.commit_identity, humans, self.cfg.repo, g.co_author)
        if release and not lead and author and g.commit_identity == "human-author":
            # no project human: koi stays the author of the release commit, requesters are co-authors
            tr.insert(1, f"Co-authored-by: {author}")
            author = None
        return author, tr

    def _agent_env(self, ticket_id: str, role: str, author: str | None) -> dict[str, str]:
        """Git identity env for an agent container: koi commits, but the human is the author in human-author mode."""
        parsed = coauthor.parse(author) if author else None
        name, email = parsed if parsed else ("koi", coauthor.KOI_EMAIL)
        return {"GIT_AUTHOR_NAME": name, "GIT_COMMITTER_NAME": "koi",
                "GIT_AUTHOR_EMAIL": email, "GIT_COMMITTER_EMAIL": coauthor.KOI_EMAIL,
                "KOI_TICKET": ticket_id, "KOI_ROLE": role}

    def merge(self, t: Ticket) -> bool:
        """Merge a ticket branch into the base: fresh base, merge commit, verify, push. Never forces.

        A ticket with `ships_with` partners merges only together with all of them (each one ready_to_merge),
        in order in one scratch workspace, verified once and pushed once; until then this returns False.
        A conflict escalates cheaply (see `_merge_from`): automatic rules, then a resolver agent (the merge
        then finishes when its run ends), then the programmer."""
        g, repo = self.cfg.git, self.cfg.repo
        if t.id in self._merges or not self._merge_slot_free() or self._runner_gate_closed():
            return False  # already prepared (its verify runs in the background), or no room for another
        self._clear_merge_ctx(t.id)  # a merge starting from scratch carries no earlier kept resolution
        branch = t.meta.get("branch")
        if not branch or not gitops.ref_exists(repo, f"refs/heads/{branch}"):
            self._needs_human(t, "ready to merge but its branch is missing")
            return False
        todo, waiting = self.ship_state(t)
        if waiting:
            return False  # stays ready_to_merge until every partner is
        members = todo if len(todo) > 1 else [t]
        if self._hotfix_lane(t):
            members = [t]  # a hotfix never ships together with anything else
        busy = {r["ticket_id"] for r in self.store.active_runs()}
        if any(m.id in busy for m in members):
            return False  # e.g. its conflict resolver is still running
        if any(m.id in c["members"] for c in self._merges.values() for m in members):
            return False  # a member is already part of a prepared merge
        remote = g.remote if gitops.has_remote(repo, g.remote) else None
        ws = self.cfg.runs_dir / f"merge-{t.id}"
        shutil.rmtree(ws, ignore_errors=True)
        try:
            if remote:
                gitops.fetch_remote(repo, remote)
            gitops.ensure_work_branch(repo, remote, g.work_branch, g.release_branch)
            if self._hotfix_lane(t):
                return self._merge_hotfix(t, ws, remote)
            base = gitops.base_ref(repo, g.remote, g.work_branch)
            gitops.prepare_workspace(repo, ws, base, None)
            gitops.enable_rerere(ws, paths.rerere_dir(self.cfg.name))
            self._set_merge_ctx(t.id, base=self._base_sha())  # what this merge is prepared on
            return self._merge_from(t, members, ws, 0, remote, {})
        except gitops.GitError as e:
            self.notify(f"{t.id}: auto-merge failed, will retry: {e}", t.id, kind="error")
            return False
        finally:
            if t.id not in self._merges:  # a pending verify still needs the workspace
                shutil.rmtree(ws, ignore_errors=True)

    def _merge_slot_free(self) -> bool:
        """Room to prepare one more merge: fewer than `limits.max_background` pending, and (with one pending)
        the machine is not overloaded. Merges do not count as agents."""
        if not self._merges:
            return True
        if len(self._merges) >= max(1, self.cfg.limits.max_background):
            return False
        try:
            return os.getloadavg()[0] <= 2 * (os.cpu_count() or 1)
        except (OSError, AttributeError):
            return True

    def _merge_ctx(self, tid: str) -> dict:
        """What the keep path needs of a prepared merge: {"base": sha, "kept": bool}. Memory first, else the store
        (it survives a koi restart); {} when unknown."""
        if tid in self._prep_base or tid in self._kept_resolution:
            return {"base": self._prep_base.get(tid), "kept": tid in self._kept_resolution}
        try:
            v = json.loads(self.store.get(f"merge_ctx:{tid}") or "null")
        except ValueError:
            v = None
        return v if isinstance(v, dict) else {}

    def _set_merge_ctx(self, tid: str, base: str | None, kept: bool | None = None) -> None:
        if kept is None:
            kept = tid in self._kept_resolution or bool(self._merge_ctx(tid).get("kept"))
        self._prep_base[tid] = base
        if kept:
            self._kept_resolution.add(tid)
        else:
            self._kept_resolution.discard(tid)
        self.store.set(f"merge_ctx:{tid}", json.dumps({"base": base, "kept": bool(kept)}))

    def _clear_merge_ctx(self, tid: str) -> None:
        self._prep_base.pop(tid, None)
        self._kept_resolution.discard(tid)
        if self.store.get(f"merge_ctx:{tid}"):
            self.store.set(f"merge_ctx:{tid}", None)

    def _merges_in_flight(self) -> list[str]:
        """Ids of every merge in flight in any form: preparing/verifying (`_merges`), pushing, parked for the
        conflict resolver, or a resolver run active (also after a restart, from the store)."""
        ids = set(self._merges) | set(self._parked_merge)
        if self._landing:
            ids.add(str(self._landing))
        ids |= {str(r["ticket_id"]) for r in self.store.active_runs() if r["role"] == "resolver" and r["ticket_id"]}
        try:
            ids |= {t.id for t in self.board.tickets() if t.status == "ready_to_merge"
                    and self.store.get(f"merge_parked:{t.id}")}
        except Exception:
            pass
        return sorted(ids, key=lambda i: (len(i), i))

    def _base_sha(self) -> str | None:
        g = self.cfg.git
        try:
            return gitops.git("rev-parse", gitops.base_ref(self.cfg.repo, g.remote, g.work_branch), cwd=self.cfg.repo)
        except gitops.GitError:
            return None

    def _adopt_ws(self, t: Ticket, ws: Path) -> Path:
        """A resolver's workspace is removed with its run: keep the merge in its own place (`merge-<id>`)."""
        canon = self.cfg.runs_dir / f"merge-{t.id}"
        if ws != canon:
            shutil.rmtree(canon, ignore_errors=True)
            shutil.move(str(ws), str(canon))
        return canon

    def _submit_rules(self, t: Ticket, members: list[Ticket], at: int, ws: Path, remote: str | None,
                      files: list[str], resolved: dict[str, dict]) -> bool:
        """Run the conflict rule commands on the background pool; `poll_background` goes on with the merge.
        False when it cannot (another merge is pending): the caller then runs them synchronously."""
        if t.id in self._merges:
            return False
        name = f"merge-{t.id}"
        ws = self._adopt_ws(t, ws)
        self._merges[t.id] = {"kind": "rules", "ticket": t.id, "ws": ws, "remote": remote, "at": at,
                              "members": [m.id for m in members], "files": files, "resolved": resolved}
        g, runner = self.cfg.git, self.runner
        rules, timeout = g.conflict_rules, g.verify_timeout_min * 60
        if not self.background.submit(
                f"rules:{t.id}", lambda: conflicts.apply_rules(
                    ws, files, rules, lambda w, c, to: runner.run_command(w, c, to, name=name), timeout),
                label="conflict rules", ticket_id=t.id):
            self._merges.pop(t.id, None)
            return False
        for m in members:
            self.board.update(m.id, log="merging: resolving conflicts")
        return True

    def _after_rules(self, t: Ticket, members: list[Ticket], at: int, ws: Path, remote: str | None,
                     resolved: dict[str, dict], files: list[str], rules) -> bool:
        """The rule commands ran in the mid-merge ws: conclude, or resolver, or the programmer."""
        m = members[at]
        if not rules.remaining:
            base_ids = conflicts.base_ticket_ids(ws, files)  # needs MERGE_HEAD: before the merge is concluded
            gitops.conclude_merge(ws)
            self._record_pair(m.id, base_ids, files)
            resolved[m.id] = {"how": "auto", "extra": []}
            self._conflict_event(m.id, "auto", files, ", ".join(sorted({r for _, r in rules.applied})))
            return self._merge_from(t, members, ws, at + 1, remote, resolved)
        if self._resolver_budget_spent(m.id):
            gitops.abort_merge(ws)
            n = self.cfg.limits.max_resolver_runs
            self._unpark_merge(t.id)
            self.store.event("conflict", f"merge conflict in {', '.join(rules.remaining)}: resolver budget "
                                         f"({n}) spent, a human resolves it", m.id)
            self._needs_human(m, f"conflicts in {', '.join(rules.remaining)}; resolver budget {n} of {n} spent")
            return False
        if not self._is_merge_head(t, members):
            if ws.exists():
                gitops.abort_merge(ws)
            if not self.store.get(f"merge_wait:{t.id}"):
                self.store.set(f"merge_wait:{t.id}", "1")
                text = (f"conflict in {', '.join(rules.remaining)}: waits for its turn to be resolved "
                        "(resolver only at the head of the merge queue)")
                self.board.update(t.id, log=f"merging: {text}")
                self._decide("merge", "wait", text, t.id)
            return False
        self.store.set(f"merge_wait:{t.id}", None)
        state = self._start_resolver(t, members, at, ws, rules.remaining, resolved)
        if state == "started":
            return False  # the merge goes on in _finish_resolver
        if state == "later":
            if ws.exists():
                gitops.abort_merge(ws)
            self.store.event("conflict", f"merge conflict in {', '.join(rules.remaining)}: resolver "
                                         "cannot start now, will retry", m.id)
            return False
        gitops.abort_merge(ws)
        self._conflict_to_programmer(m, members, at, files)
        return False

    def _verify_plan(self, ws: Path, related: bool = True) -> tuple[str, str]:
        """(command, cpus) of a merge verify: pytest gets xdist when installed and, with `git.verify_related_first`,
        its related tests first (`related && full`, one background job). Other commands run as configured."""
        from koi import detect
        g = self.cfg.git
        cpus = detect.verify_cpu_count(self.cfg.limits.verify_cpus)
        cmd = g.verify_command or ""
        if not detect.is_pytest(cmd):
            return cmd, cpus
        rel: list[str] = []
        if related and g.verify_related_first:
            try:
                changed = gitops.git("diff", "--name-only", "HEAD^1", "HEAD", cwd=ws).splitlines()
                tests = [f for f in gitops.git("ls-files", "*test_*.py", cwd=ws).splitlines()]
                rel = detect.related_tests(changed, tests)
            except gitops.GitError:
                rel = []
        return detect.related_first(cmd, rel, detect.parallel_verify(cmd, cpus)), cpus

    def _submit_verify(self, kind: str, t: Ticket, ws: Path, remote: str | None, **ctx) -> bool:
        """Run `verify_command` in ws on the background pool; `poll_background` completes the merge later.
        False when it cannot (another merge is pending): the caller then verifies synchronously."""
        g = self.cfg.git
        if t.id in self._merges and self._merges[t.id]["kind"] != "rules":
            return False
        name = f"merge-{t.id}"
        ws = self._adopt_ws(t, ws)
        members = ctx.pop("members", None) or [t]
        self._merges[t.id] = {"kind": kind, "ticket": t.id, "ws": ws, "remote": remote,
                              "members": [m.id for m in members], "base": self._merge_ctx(t.id).get("base"),
                              "verify_t0": time.monotonic(), **ctx}
        cmd, cpus = self._verify_plan(ws, related=kind == "merge")
        timeout = g.verify_timeout_min * 60
        runner = self.runner
        if not self.background.submit(f"merge:{t.id}", lambda: runner.run_command(ws, cmd, timeout, name=name, cpus=cpus),
                                      label=f"{kind} tests", ticket_id=t.id):
            self._merges.pop(t.id, None)
            return False
        for m in members:
            self.board.update(m.id, log="merging: running tests")
        return True

    def poll_background(self) -> None:
        """Finish the merge or hotfix whose verify command ended (engine thread; called every tick)."""
        for fin in self.background.poll():
            if fin.key.startswith("refresh:"):
                self._finish_refresh(fin)
                continue
            if fin.key.startswith("check:"):
                try:
                    self._finish_check(fin)
                except Exception as e:  # noqa: BLE001
                    self.store.event("check_error", f"finishing the check failed: {e}", fin.ticket_id)
                continue
            if fin.key.startswith("sweep:"):
                self._finish_sweep(fin)
                continue
            ctx = self._merges.get(fin.ticket_id or "")
            if (not fin.key.startswith(("merge:", "rules:")) or not ctx
                    or fin.key.split(":", 1)[0] != ("rules" if ctx["kind"] == "rules" else "merge")):
                continue
            del self._merges[ctx["ticket"]]
            ws = ctx["ws"]
            try:
                if fin.error is not None:
                    raise fin.error
                t = self.board.get(ctx["ticket"])
                members = [self.board.get(mid) for mid in ctx["members"]]
                if any(m.status != "ready_to_merge" for m in members):
                    self.store.event("merge_error", "tickets changed while the merge tests ran; starts over later",
                                     t.id)
                elif ctx["kind"] == "rules":
                    self._after_rules(t, members, ctx["at"], ws, ctx["remote"], ctx["resolved"], ctx["files"],
                                      fin.result)
                elif ctx["kind"] == "hotfix":
                    code, output = fin.result
                    self._complete_hotfix(t, ws, ctx["remote"], ctx["rel"], ctx["tag"], ctx["version"], code, output)
                else:
                    code, output = fin.result
                    now = self._base_sha()
                    if code == 0 and ctx.get("base") and now and now != ctx["base"]:
                        # another merge landed meanwhile: re-merge on the new tip (no AI), reuse or re-run the tests
                        self._remerge(t, members, ws, ctx["info"], ctx["remote"], ctx["resolved"], ctx["base"],
                                      ctx.get("tries", 0))
                    else:
                        self._complete_merge(t, members, ws, ctx["info"], ctx["remote"], ctx["resolved"], code,
                                             output, tries=ctx.get("tries", 0),
                                             timings={**(ctx.get("timings") or {}),
                                                      "verify": time.monotonic() - ctx.get("verify_t0", time.monotonic())})
            except gitops.GitError as e:
                self.notify(f"{ctx['ticket']}: auto-merge failed, will retry: {e}", ctx["ticket"], kind="error")
            except Exception as e:  # noqa: BLE001 - one bad merge must not stop the loop
                self.store.event("merge_error", f"finishing the merge failed: {e}", ctx["ticket"])
            finally:
                if ctx["ticket"] not in self._merges:  # a retry (merge again) may have started a new one
                    shutil.rmtree(ws, ignore_errors=True)

    def background_state(self) -> list[dict]:
        """What runs in the background, for state.json (so koi is not reported as idle or stopped)."""
        checks = [{"kind": "check", "ticket": tid, "state": "running the full check"} for tid in sorted(self._checks)]
        merges = [{"kind": c["kind"], "ticket": c["ticket"],
                   "state": "resolving conflicts" if c["kind"] == "rules" else "running tests"}
                  for c in self._merges.values()]
        landing = [{"kind": "landing", "ticket": self._landing, "state": "pushing to the base branch"}] \
            if self._landing else []
        return merges + landing + checks

    def _merge_from(self, t: Ticket, members: list[Ticket], ws: Path, start: int, remote: str | None,
                    resolved: dict[str, dict]) -> bool:
        """Merge members[start:] into the checked-out ws, then verify, publish and record the merge.

        On a conflict: automatic rules (`conflicts.apply_rules`), then a resolver run that continues here when
        it ends (`_finish_resolver`), then the programmer handoff (`_conflict`, not a bounce). `resolved` maps
        member id -> how its conflict was resolved ({"how": "auto"|"resolver", "extra": [...], "diff": ...})."""
        g, repo = self.cfg.git, self.cfg.repo
        t0 = time.monotonic()  # per call, so a resumed merge after a resolver doesn't count the resolver's time
        grouped = len(members) > 1
        info = gitops.git("rev-parse", "HEAD", cwd=ws)
        for i in range(start, len(members)):
            m = members[i]
            mb = m.meta["branch"]
            gitops.git("fetch", "-q", str(repo), f"+refs/heads/{mb}:refs/heads/{mb}", cwd=ws)
            author, tr = self._identity([m])
            gitops.set_trailers(ws, tr)  # the hook also covers conclude_merge for this member
            gitops.set_author(ws, author)
            ok, res, replayed = gitops.merge_with_memory(ws, mb, f"{m.id}: {m.title} (merged by koi)")
            if ok:
                info = str(res)
                if replayed:
                    resolved[m.id] = {"how": "replayed", "files": replayed}
                    self.store.event("merge", "resolution replayed from memory (no AI)", m.id)
                continue
            files = list(res)
            if self.cfg.limits.conflict_resolver:
                if self._submit_rules(t, members, i, ws, remote, files, resolved):
                    return False  # the rule commands run in the background; `_after_rules` goes on
                rules = conflicts.apply_rules(ws, files, g.conflict_rules, self.runner.run_command,
                                              g.verify_timeout_min * 60)
                return self._after_rules(t, members, i, ws, remote, resolved, files, rules)
            elif gitops._resolve_union(ws, files):  # resolver off: union files only, as before
                info = gitops.conclude_merge(ws)
                continue
            gitops.abort_merge(ws)
            self._conflict_to_programmer(m, members, i, files)
            return False
        timings: dict[str, float] = {}
        timings["fetch_merge"] = time.monotonic() - t0
        reused = self._reusable_check(members, ws, resolved)
        if reused:
            return self._complete_merge(t, members, ws, info, remote, resolved, 0, "", reused=reused, timings=timings)
        if g.verify_command:
            if self._submit_verify("merge", t, ws, remote, members=members, info=info, resolved=resolved,
                                   timings=timings):
                return False  # tests run in the background; `_complete_merge` finishes the merge
            v0 = time.monotonic()
            with self._busy(f"running merge tests for {', '.join(x.id for x in members)}"):
                cmd, cpus = self._verify_plan(ws)
                code, output = self.runner.run_command(ws, cmd, g.verify_timeout_min * 60, cpus=cpus)
            timings["verify"] = time.monotonic() - v0
        else:
            code, output = 0, ""
        return self._complete_merge(t, members, ws, info, remote, resolved, code, output, timings=timings)

    def _verify_saved_s(self) -> float:
        """Median seconds of the last 5 verifies that ran (earlier merge decisions); 0 when none."""
        import statistics
        durs: list[float] = []
        try:
            for d in self.store.decisions(None, 300):
                data = d.get("data") or {}
                if d.get("kind") != "merge" or data.get("verify") != "ran":
                    continue
                v = (data.get("timings") or {}).get("verify")
                if isinstance(v, (int, float)):
                    durs.append(float(v))
                if len(durs) >= 5:
                    break
        except Exception:  # noqa: BLE001 - a statistic must not stop a merge
            return 0.0
        return round(statistics.median(durs), 1) if durs else 0.0

    def _remerge(self, t: Ticket, members: list[Ticket], ws: Path, info: str, remote: str | None,
                 resolved: dict[str, dict], old_base: str, tries: int = 0) -> bool:
        """The tip moved after this merge was prepared and tested on `old_base`: merge the members again on the
        new tip, without AI. If what they change does not overlap the files that landed meanwhile (or the merged
        tree is the tested one) the green test result is reused; otherwise the tests run again. A conflict (or a
        merge that was resolved, or too many moves) starts over with `merge`, which may call the resolver."""
        repo, g = self.cfg.repo, self.cfg.git
        if remote:
            gitops.fetch_remote(repo, remote)
        new_base = self._base_sha()
        if resolved and tries < 3 and new_base and old_base:
            return self._keep_resolved(t, members, ws, info, remote, resolved, old_base, new_base, tries)
        if resolved or tries >= 3 or not new_base or not old_base:
            self.store.event("merge", f"base moved ({old_base[:8]}): preparing the merge again", t.id)
            shutil.rmtree(ws, ignore_errors=True)
            return self.merge(t)
        mine = gitops.changed_files(ws, old_base, info)
        landed = gitops.changed_files(repo, old_base, new_base)
        tested = gitops.tree_id(ws, info)
        shutil.rmtree(ws, ignore_errors=True)
        gitops.prepare_workspace(repo, ws, gitops.base_ref(repo, g.remote, g.work_branch), None)
        gitops.enable_rerere(ws, paths.rerere_dir(self.cfg.name))
        self._set_merge_ctx(t.id, base=new_base)
        info2 = gitops.git("rev-parse", "HEAD", cwd=ws)
        replay: dict[str, dict] = {}
        for m in members:
            mb = m.meta["branch"]
            gitops.git("fetch", "-q", str(repo), f"+refs/heads/{mb}:refs/heads/{mb}", cwd=ws)
            author, tr = self._identity([m])
            gitops.set_trailers(ws, tr)
            gitops.set_author(ws, author)
            ok, res, replayed = gitops.merge_with_memory(ws, mb, f"{m.id}: {m.title} (merged by koi)")
            if ok and replayed:
                replay[m.id] = {"how": "replayed", "files": replayed}
                self.store.event("merge", "resolution replayed from memory (no AI)", m.id)
            if not ok:  # a real new conflict: the normal path (rules, resolver)
                gitops.abort_merge(ws)
                self.store.event("merge", f"base moved ({old_base[:8]} -> {new_base[:8]}): new conflict", t.id)
                shutil.rmtree(ws, ignore_errors=True)
                return self.merge(t)
            info2 = str(res)
        if not replay and (not (mine & landed) or gitops.tree_id(ws, "HEAD") == tested):
            self.store.event("merge", f"base moved ({old_base[:8]} -> {new_base[:8]}): no overlap, "
                                      "test result reused", t.id)
            return self._complete_merge(t, members, ws, info2, remote, {}, 0, "", tries=tries + 1)
        self.store.event("merge", f"base moved ({old_base[:8]} -> {new_base[:8]}): files overlap, "
                                  "running the tests again", t.id)
        if self._submit_verify("merge", t, ws, remote, members=members, info=info2, resolved=replay,
                               tries=tries + 1):
            return False
        with self._busy(f"running merge tests for {', '.join(x.id for x in members)}"):
            cmd, cpus = self._verify_plan(ws)
            code, output = self.runner.run_command(ws, cmd, g.verify_timeout_min * 60, cpus=cpus)
        return self._complete_merge(t, members, ws, info2, remote, replay, code, output, tries=tries + 1)

    def _keep_resolved(self, t: Ticket, members: list[Ticket], ws: Path, info: str, remote: str | None,
                       resolved: dict[str, dict], old_base: str, new_base: str, tries: int) -> bool:
        """The base moved after a conflict was resolved and tested: merge the new base INTO the resolved merge
        (no resolver). A conflict starts over with `merge`. No overlap with the files that landed -> the test
        result is reused, else the tests run again."""
        repo, g = self.cfg.repo, self.cfg.git
        try:
            mine = gitops.changed_files(ws, old_base, info)
            landed = gitops.changed_files(repo, old_base, new_base)
            gitops.git("fetch", "-q", str(repo), f"+{gitops.base_ref(repo, g.remote, g.work_branch)}"
                       ":refs/remotes/origin/main", cwd=ws)
            author, tr = self._identity(members)
            gitops.set_trailers(ws, tr)
            gitops.set_author(ws, author)
            ok, res = gitops.merge_keep_conflict(ws, new_base,
                                                 f"{t.id}: update merge onto {g.work_branch} (merged by koi)")
        except gitops.GitError:
            ok, res = False, []
        if not ok:
            gitops.abort_merge(ws)
            self.store.event("merge", f"base moved ({old_base[:8]} -> {new_base[:8]}): "
                                      "base moved: new conflict on the resolved merge", t.id)
            shutil.rmtree(ws, ignore_errors=True)
            return self.merge(t)
        info2 = str(res)
        self._set_merge_ctx(t.id, base=new_base, kept=True)
        if not (mine & landed):
            self.store.event("merge", f"base moved ({old_base[:8]} -> {new_base[:8]}): resolved merge kept, "
                                      "no overlap, test result reused (no AI)", t.id)
            return self._complete_merge(t, members, ws, info2, remote, resolved, 0, "", tries=tries + 1)
        self.store.event("merge", f"base moved ({old_base[:8]} -> {new_base[:8]}): resolved merge kept, "
                                  "files overlap, running the tests again (no AI)", t.id)
        if self._submit_verify("merge", t, ws, remote, members=members, info=info2, resolved=resolved,
                               tries=tries + 1):
            return False
        with self._busy(f"running merge tests for {', '.join(x.id for x in members)}"):
            cmd, cpus = self._verify_plan(ws)
            code, output = self.runner.run_command(ws, cmd, g.verify_timeout_min * 60, cpus=cpus)
        return self._complete_merge(t, members, ws, info2, remote, resolved, code, output, tries=tries + 1)

    def _reusable_check(self, members: list[Ticket], ws: Path, resolved: dict[str, dict]) -> int:
        """The number of the koi check whose result covers this merge, else 0. Strict: one ticket, no conflict,
        the verify command is the command that ran (or one the CI check ran green: `covers`), and the merged tree (computed here, by koi) is the tree
        that passed. Anything else verifies again."""
        g = self.cfg.git
        if len(members) != 1 or resolved or not g.verify_command or self._hotfix_lane(members[0]):
            return 0
        try:
            rec = json.loads(self.store.get(f"check_result:{members[0].id}") or "null")
            vc = g.verify_command.strip()
            if not rec or rec.get("tree") != gitops.tree_id(ws, "HEAD"):
                return 0
            if rec.get("cmd") != vc and vc not in (rec.get("covers") or []):
                return 0
            return int(rec.get("n") or 0)
        except (ValueError, TypeError, gitops.GitError):
            return 0

    def _complete_merge(self, t: Ticket, members: list[Ticket], ws: Path, info: str, remote: str | None,
                        resolved: dict[str, dict], code: int, output: str, reused: int = 0, tries: int = 0,
                        timings: dict[str, float] | None = None) -> bool:
        """The merge in ws is verified (`code`/`output` of the verify command): record a failure, or publish.
        A rejected push (the tip moved) goes through `_remerge`, like a base that moved during the tests."""
        g, repo = self.cfg.git, self.cfg.repo
        grouped = len(members) > 1
        if code != 0 and self._infra_command(code, output, t.id):
            self.store.event("runner_gate", "merge tests could not start (Docker); the merge waits", t.id)
            return False  # stays ready_to_merge; no bounce, no counters; `merge` waits for the gate
        if code != 0:
            if any(r.get("how") == "replayed" for r in resolved.values()):
                shutil.rmtree(paths.rerere_dir(self.cfg.name), ignore_errors=True)
                self.store.event("merge", "replayed resolution failed the tests; memory cleared", t.id)
                self.merge(self.board.get(t.id))  # the normal path: rules, then the resolver
                return False
            by_agent = [mid for mid, r in resolved.items() if r.get("how") == "resolver"]
            if by_agent:  # the resolution may be what broke it: never pushed, next tier or the programmer
                for mid in by_agent:
                    self._resolver_failed(self.board.get(mid),
                                          f"`{g.verify_command}` failed on the resolved merge (exit {code})",
                                          retry=False, output=output)
                self.merge(self.board.get(t.id))
                return False
            group_note = (f"\nThe merged code held {', '.join(m.id for m in members)} together "
                          "(they ship together); any of them may cause it.\n") if grouped else ""
            for m in members:
                self._judge(m.id, "reviewer", 0)  # approved code that fails once merged
                self._judge(m.id, CODING_ROLES, 0)
                self.board.add_handoff(m.id, "coordinator", (
                    f"# {m.id} · coordinator\n## Checks failed after merging with the latest "
                    f"{g.work_branch}\nCommand: `{g.verify_command}` (exit {code})\n{group_note}\n"
                    f"```\n{output[-3000:]}\n```\n\n"
                    f"## Next step\nRebase onto {g.work_branch} (in your workspace it is also called `origin/main`) and fix the failures.\n"))
            self._bounce(self.board.get(members[-1].id), f"`{g.verify_command}` failed on the merged code")
            return False
        try:  # only tested resolutions are remembered
            gitops.save_rerere(ws, paths.rerere_dir(self.cfg.name))
        except OSError:
            pass
        p0 = time.monotonic()
        self._landing = t.id
        try:
            gitops.publish_merge(repo, ws, info, remote, g.work_branch)
        except gitops.GitError:
            old = self._merge_ctx(t.id).get("base")
            if remote:
                gitops.fetch_remote(repo, remote)
            now = self._base_sha()
            recovered = False
            if not old and now:  # the context was lost (koi restarted): the merge itself says what it was built on
                try:
                    gitops.git("fetch", "-q", str(repo), f"+{gitops.base_ref(repo, g.remote, g.work_branch)}"
                               ":refs/remotes/origin/main", cwd=ws)
                    old = gitops.merge_base(ws, info, now)
                    recovered = True
                except gitops.GitError:
                    old = None
            if not (old and now and now != old):
                raise
            self.store.event("merge", f"push rejected, base moved ({old[:8]} -> {now[:8]})"
                             + ("; base recovered from the merge" if recovered else ""), t.id)
            return self._remerge(t, members, ws, info, remote, resolved, old, tries)
        finally:
            self._landing = None
        timings = {**(timings or {}), "push": time.monotonic() - p0}
        timings = {k: round(v, 1) for k, v in timings.items()}
        extra_data: dict = {"timings": timings}
        if g.verify_command:
            extra_data["verify"] = "reused" if reused else "ran"
            if reused:
                extra_data["saved_s"] = self._verify_saved_s()
        ids = [m.id for m in members]
        for m in members:
            self.store.set(f"resolver:{m.id}", None)
            together = f", together with {', '.join(i for i in ids if i != m.id)}" if grouped else ""
            extra = {"conflict_with_base": False} if self.board.get(m.id).meta.get("conflict_with_base") else {}
            self._judge_merged(m.id)
            if m.id not in resolved and not int(self.board.get(m.id).meta.get("conflicts") or 0):
                self.store.event("merge", "kind=none", m.id)  # clean merge (conflicts counted when they happen)
            waits = sorted(i for i in self._parked_merge if i not in ids)
            while_ = f"; merged while {', '.join(waits)} waits" if waits else ""
            self._unpark_merge(m.id)
            self.board.update(m.id, status="done", merged=info[:12], **extra,
                              log=f"merged into {g.work_branch} ({info[:12]}{together}{while_})")
            if reused:
                self.store.event("check", f"verify reused from koi check {reused}", m.id)
            self.store.set(f"check_result:{m.id}", None)
            kept = bool(self._merge_ctx(t.id).get("kept"))
            self._decide("merge", "merged", (f"verify reused from koi check {reused}, " if reused else "checks passed, ")
                         + f"merged into {g.work_branch}{together}"
                         + (", resolved merge kept after the base moved (no AI)" if kept else "")
                         + (", resolution replayed from memory (no AI)"
                            if resolved.get(m.id, {}).get("how") == "replayed" else ""), m.id,
                         {"sha": info[:12], "conflict": resolved.get(m.id, {}).get("how", "none"),
                          **({"kept_resolution": True} if kept else {}),
                          **({"replayed": True} if resolved.get(m.id, {}).get("how") == "replayed" else {}),
                          **({"verify_reused": reused} if reused else {}), **extra_data})
            if (why := self._blocking_why(m.id)):
                self._needs_human(self.board.get(m.id), why, return_to="done")
        for m in members:
            self._clear_merge_ctx(m.id)
        self._clear_merge_ctx(t.id)
        if grouped:
            self.notify(f"{', '.join(ids)} merged together into {g.work_branch} ✔", t.id, kind="done")
        else:
            self.notify(f"{t.id} “{t.title}” merged into {g.work_branch} ✔", t.id, kind="done")
        for mid, r in resolved.items():
            if r.get("extra"):
                self._note_resolution_extra(mid, r, info)
        for m in members:
            self._note_unreleased(m.id)
            self.apply_brain(self.board.get(m.id))
            if g.delete_merged_branch:
                gitops.delete_branch(repo, m.meta["branch"], remote)
        if (remote and gitops.fast_forward_checkout(repo, remote, g.work_branch)
                and g.self_update and g.work_branch == g.release_branch):
            self.self_updated = True
        try:
            self.integrate_early(ids, wait=False)
        except Exception as e:  # never undo or fail the merge that triggered it
            self.store.event("integrate_error", f"updating in-flight branches failed: {e}", t.id)
        return True

    # --------------------------------------------------------- hotfix lane
    def _merge_hotfix(self, t: Ticket, ws: Path, remote: str | None) -> bool:
        """Hotfix lane: merge the ticket into the release branch, verify, tag the next patch release, publish, then
        merge the release branch back into the work branch. Never forces; nothing is published unless every
        step before it worked. A merge-back conflict leaves the release done and asks a human (`human_actions`)."""
        from koi import release as release_mod

        g, repo = self.cfg.git, self.cfg.repo
        rel, work, branch = g.release_branch, g.work_branch, t.meta["branch"]
        rel_ref = gitops.base_ref(repo, g.remote, rel)
        if not gitops.ref_exists(repo, rel_ref):
            self._needs_human(t, f"hotfix: release branch {rel} does not exist")
            return False
        author, tr = self._identity([t])
        ok, res = gitops.merge_in_workspace(repo, ws, rel_ref, branch, f"{t.id}: {t.title} (merged by koi)", tr, author)
        if not ok:
            self.board.add_handoff(t.id, "coordinator", (
                f"# {t.id} · coordinator\n## Merge conflict\nThis hotfix no longer merges into {rel}. "
                f"Conflicting files:\n{res}\n\n## Next step\nRebase onto origin/{rel} (not {work}), resolve the "
                "conflicts keeping both sides' intent, run the tests and commit.\n"))
            self._conflict_event(t.id, "programmer", str(res).split(), "hotfix")
            self._conflict(self.board.get(t.id), f"hotfix conflicts with {rel}")
            return False
        last = gitops.last_tag(repo, rel_ref)
        changelog = ws / "CHANGELOG.md"
        text = changelog.read_text() if changelog.is_file() else "# Changelog\n\n## Unreleased\n"
        if "## Unreleased" not in text:
            text = text.rstrip("\n") + "\n\n## Unreleased\n"
        if not release_mod.unreleased_lines(text):  # the ticket's own changelog line, else one from its title
            text = text.replace("## Unreleased\n", f"## Unreleased\n\n- {t.title} ({t.id})\n", 1)
        version = release_mod.next_patch(last)[1:] if last else release_mod.next_version(text, None)
        tag = f"v{version}"
        if gitops.ref_exists(repo, f"refs/tags/{tag}"):
            self.notify(f"{t.id}: hotfix release tag {tag} already exists; will retry", t.id, kind="error")
            return False
        changelog.write_text(release_mod.roll_changelog(text, version, dt.date.today().isoformat()))
        release_mod.bump_files(ws, version)
        gitops.git("add", "-A", cwd=ws)
        gitops.git("commit", "-q", "-m", f"Release {tag}", cwd=ws)
        if g.verify_command:
            if self._submit_verify("hotfix", t, ws, remote, rel=rel, tag=tag, version=version):
                return False  # tests run in the background; `_complete_hotfix` finishes the release
            cmd, cpus = self._verify_plan(ws, related=False)
            code, output = self.runner.run_command(ws, cmd, g.verify_timeout_min * 60, cpus=cpus)
        else:
            code, output = 0, ""
        return self._complete_hotfix(t, ws, remote, rel, tag, version, code, output)

    def _complete_hotfix(self, t: Ticket, ws: Path, remote: str | None, rel: str, tag: str, version: str,
                         code: int, output: str) -> bool:
        """The hotfix commit in ws is verified: bounce on a red run, else tag, publish and merge back."""
        from koi import release as release_mod

        g, repo, branch = self.cfg.git, self.cfg.repo, t.meta["branch"]
        changelog = ws / "CHANGELOG.md"
        if code != 0 and self._infra_command(code, output, t.id):
            self.store.event("runner_gate", "hotfix tests could not start (Docker); the hotfix waits", t.id)
            return False
        if code != 0:
            self._judge(t.id, "reviewer", 0)
            self._judge(t.id, CODING_ROLES, 0)
            self.board.add_handoff(t.id, "coordinator", (
                f"# {t.id} · coordinator\n## Checks failed after merging with the latest {rel}\n"
                f"Command: `{g.verify_command}` (exit {code})\n\n```\n{output[-3000:]}\n```\n\n"
                f"## Next step\nRebase onto origin/{rel} and fix the failures.\n"))
            self._bounce(self.board.get(t.id), f"`{g.verify_command}` failed on the merged hotfix")
            return False
        notes = release_mod.section_text(changelog.read_text(), version)
        gitops.git("tag", "-a", tag, "-m", f"Release {tag}\n\n{notes}" if notes else f"Release {tag}", cwd=ws)
        sha = gitops.git("rev-parse", "HEAD", cwd=ws)
        self._publish_release(ws, sha, tag, remote, [rel])
        self._judge_merged(t.id)
        if not int(self.board.get(t.id).meta.get("conflicts") or 0):
            self.store.event("merge", "kind=none", t.id)
        self.board.update(t.id, status="done", merged=sha[:12], released=tag,
                          log=f"hotfix merged into {rel} and released as {tag} ({sha[:12]})")
        if (why := self._blocking_why(t.id)):
            self._needs_human(self.board.get(t.id), why, return_to="done")
        self.notify(f"{t.id} “{t.title}” hotfix released as {tag} on {rel} ✔", t.id, kind="release")
        self.apply_brain(self.board.get(t.id))
        if g.delete_merged_branch:
            gitops.delete_branch(repo, branch, remote)
        self._merge_back(t, tag, remote)
        return True

    def _merge_back(self, t: Ticket, tag: str, remote: str | None) -> None:
        """Merge the hotfix release into the work branch so dev has the fix. A conflict is never left half-merged:
        the ticket gets an open human action naming the files."""
        g, repo = self.cfg.git, self.cfg.repo
        rel, work = g.release_branch, g.work_branch
        ws = self.cfg.runs_dir / f"merge-back-{t.id}"
        shutil.rmtree(ws, ignore_errors=True)
        try:
            author, tr = self._identity([t])
            gitops.prepare_workspace(repo, ws, gitops.base_ref(repo, g.remote, work), None, tr, author)
            gitops.git("fetch", "-q", str(repo), f"+refs/tags/{tag}:refs/tags/{tag}", cwd=ws)
            ok, info = gitops.merge_into_workspace(ws, f"refs/tags/{tag}^{{commit}}", f"Merge {rel} ({tag}) into {work}")
            if ok:
                gitops.publish_merge(repo, ws, info, remote, work)
                if remote:
                    gitops.fast_forward_checkout(repo, remote, work)
                self.store.event("merge_back", f"{rel} ({tag}) merged into {work}", t.id)
                return
            why = f"merging {rel} ({tag}) into {work} conflicts: {info}"
        except gitops.GitError as e:
            why = f"merging {rel} ({tag}) into {work} failed: {e}"
        finally:
            shutil.rmtree(ws, ignore_errors=True)
        self.store.event("merge_back_conflict", why, t.id)
        action = {"what": f"Merge {rel} into {work} by hand ({tag} is released, {work} lacks it)",
                  "why": why, "how": f"git checkout {work} && git merge {rel}; resolve the conflicts, commit, push",
                  "blocking": False, "role": "coordinator", "status": "open"}
        try:
            allv, _added, _merged = human_actions.merge(self.board.get(t.id), [action])
            self.board.update(t.id, human_actions=allv, log=f"hotfix merge-back needs you: {why}")
        except Exception as e:  # noqa: BLE001 - the notification below still reaches the owner
            self.store.event("human_action_error", f"could not record merge-back action: {e}", t.id)
        self.notify(f"{t.id}: hotfix {tag} is released, but {why}. Merge {rel} into {work} by hand.", t.id,
                    kind="human_action")

    # ------------------------------------------------------ merge conflicts
    def _conflict_event(self, tid: str, how: str, files: list[str], detail: str = "") -> None:
        """One `conflict` event per resolution: how=auto|resolver|programmer (+ files, cost, …) for reports."""
        self.store.event("conflict", f"resolution={how} files={','.join(files)}" + (f" {detail}" if detail else ""),
                         tid)

    def _conflict_to_programmer(self, m: Ticket, members: list[Ticket], at: int, files: list[str]) -> None:
        """Step d: today's handoff to the programmer to rebase. Counts in `conflicts`, never in `bounces`."""
        g = self.cfg.git
        tries = int(json.loads(self.store.get(f"resolver:{m.id}") or "{}").get("tries") or 0)
        self.store.set(f"resolver:{m.id}", None)
        before = (f"\nIt was merged after {', '.join(x.id for x in members[:at])} (they ship together), "
                  "so the conflict may be with their changes.\n") if at else ""
        tried = (f"\nkoi's conflict resolver tried {tries}x and could not resolve it safely.\n") if tries else ""
        self.board.add_handoff(m.id, "coordinator", (
            f"# {m.id} · coordinator\n## Merge conflict\nThe branch no longer merges into "
            f"{g.work_branch}. Conflicting files:\n" + "\n".join(files) + f"\n{before}{tried}\n## Next step\n"
            f"Rebase onto {g.work_branch} (in your workspace that branch is called `origin/main`): run `git rebase origin/main`, resolve the conflicts keeping both sides' intent, run the tests and "
            "commit.\n"))
        self._conflict_event(m.id, "programmer", files, f"resolver_tries={tries}")
        self._conflict(self.board.get(m.id), "merge conflict with the base branch")

    def _resolver_blocker(self, active: list | None = None) -> str | None:
        """Why a conflict resolver cannot start now (paused, no free slot, budget), or None when it can."""
        active = self.store.active_runs() if active is None else active
        if self.is_paused():
            until = self.paused_until()
            return f"paused until {until.astimezone():%H:%M}" if until else "paused"
        if sum(r["role"] == "resolver" for r in active) >= self.cfg.roles["resolver"].max_parallel:
            return "no free resolver slot"
        if min(self.cfg.billing.max_parallel, self.budget.gate().allowed) - len(active) <= 0:
            return "no free slot or budget"
        if self.global_free is not None and self.global_free() <= 0:
            return "no free slot (max_agents_total)"
        return None

    def _park_merge(self, t: Ticket, why: str) -> None:
        """Park a merge that waits for the resolver: it frees the merge slot, the others go on. Logged once."""
        first = t.id not in self._parked_merge
        self._parked_merge[t.id] = {"why": why}
        self.store.set(f"merge_parked:{t.id}", json.dumps({"why": why}))  # for `koi status` (another process)
        if first:
            text = f"waiting for the conflict resolver ({why}); other ready tickets merge meanwhile"
            self.board.update(t.id, log=f"merge parked: {text}")
            self._decide("merge", "parked", text, t.id)

    def _unpark_merge(self, ticket_id: str) -> None:
        if self._parked_merge.pop(ticket_id, None) is not None or self.store.get(f"merge_parked:{ticket_id}"):
            self.store.set(f"merge_parked:{ticket_id}", None)

    def _start_resolver(self, t: Ticket, members: list[Ticket], at: int, ws: Path, files: list[str],
                        resolved: dict[str, dict]) -> str:
        """Start a resolver run IN the mid-merge ws (moved into the run's repo/). Returns "started", "later"
        (paused, no free slot: the merge is retried later) or "exhausted" (tries used up: the programmer)."""
        m = members[at]
        key = f"resolver:{m.id}"
        tries = int(json.loads(self.store.get(key) or "{}").get("tries") or 0)
        if tries >= RESOLVER_TRIES:
            return "exhausted"
        active = self.store.active_runs()
        if (why := self._resolver_blocker(active)):
            self._park_merge(t, why)
            return "later"
        model = self._resolver_model(m, tries)
        run_id = self.store.add_run(m.id, "resolver", model, tool=self.cfg.tool)
        self._count_resolver_run(m.id)  # every run counts toward limits.max_resolver_runs, whatever its outcome
        workdir = self.cfg.runs_dir / f"{run_id:05d}-{m.id}-resolver"
        try:
            for sub in ("ctx", "out", "home"):
                (workdir / sub).mkdir(parents=True, exist_ok=True)
            ctx = workdir / "ctx"
            pre = conflicts.snapshot(ws, files)
            theirs = gitops.git("rev-parse", "MERGE_HEAD", cwd=ws)
            (ctx / "conflicts.md").write_text(conflicts.hunks_markdown(ws, files))
            base_ids = conflicts.base_ticket_ids(ws, files)
            (ctx / "tickets.md").write_text(self._resolver_tickets(m, base_ids))
            shutil.move(str(ws), str(workdir / "repo"))
            spec = RunSpec(
                run_id=run_id, ticket_id=m.id, role="resolver", model=model, workdir=workdir,
                tools=self.cfg.roles["resolver"].tools, max_turns=self.cfg.roles["resolver"].max_turns, tool=self.cfg.tool,
                max_budget_usd=self.budget.run_budget_usd(m.id),
                secret_env=["ANTHROPIC_API_KEY"] if self.cfg.billing.mode == "api" else ["CLAUDE_CODE_OAUTH_TOKEN"],
                env=self._agent_env(m.id, "resolver", self._identity([m])[0]),
            )
            root = self.runner.agent_root(spec)
            (ctx / "system.md").write_text(prompts.system_prompt("resolver", self.cfg.roles_dir))
            (ctx / "prompt.md").write_text(prompts.resolver_prompt(m.id, root, files, self.cfg.git.verify_command))
            self.store.set(key, json.dumps({
                "tries": tries, "run": run_id, "trigger": t.id, "members": [x.id for x in members], "at": at,
                "files": files, "theirs": theirs, "base_ids": base_ids, "pre": pre, "resolved": resolved}))
            handle = self.runner.start(spec)
        except Exception as e:
            self.store.update_run(run_id, status="failed", ended_at=_now(), outcome="start_failed",
                                  workdir=str(workdir))
            self.store.set(key, json.dumps({"tries": tries + 1}))
            for sub in ("repo", "home"):
                shutil.rmtree(workdir / sub, ignore_errors=True)
            self.notify(f"{m.id}: could not start the conflict resolver: {e}", m.id, kind="error")
            self._park_merge(t, "resolver could not start")
            return "later"
        self.store.update_run(run_id, handle=handle, workdir=str(workdir))
        self._unpark_merge(t.id)
        self.board.update(m.id, log=f"resolver: started run {run_id} ({model}) for the merge conflict in "
                                    f"{', '.join(files)}")
        self.store.event("run_started", f"resolver run {run_id} ({model})", m.id)
        self._decide("resolver", "start", f"merge conflict in {', '.join(files)}: try {tries + 1} of {RESOLVER_TRIES} "
                     f"on {model}", m.id, {"run": run_id})
        return "started"

    def _resolver_runs(self, tid: str) -> dict:
        """Resolver runs of a ticket so far (store `resolver_runs:<id>`, never reset): {"runs": n, "cost": usd}."""
        try:
            data = json.loads(self.store.get(f"resolver_runs:{tid}") or "{}")
        except (TypeError, ValueError):
            data = {}
        return {"runs": int(data.get("runs") or 0), "cost": float(data.get("cost") or 0.0)}

    def _count_resolver_run(self, tid: str, runs: int = 1, cost: float = 0.0) -> None:
        data = self._resolver_runs(tid)
        data["runs"] += runs
        data["cost"] = round(data["cost"] + cost, 6)
        self.store.set(f"resolver_runs:{tid}", json.dumps(data))

    def _resolver_budget_spent(self, tid: str) -> bool:
        """`limits.max_resolver_runs` reached (0 = unlimited): the ticket merges without a resolver."""
        n = self.cfg.limits.max_resolver_runs
        return n > 0 and self._resolver_runs(tid)["runs"] >= n

    def _is_merge_head(self, t: Ticket, members: list[Ticket]) -> bool:
        """Is this merge first in the merge queue (`_merge_order`)? Only the head may start a resolver.
        Tickets that wait for ships_with partners cannot land and are skipped; a group is the head when any
        member is."""
        ids = {t.id} | {m.id for m in members}
        for x in self._merge_order(self.cfg.git.work_branch):
            if x.id in ids:
                return True
            if self.ship_state(x)[1]:
                continue
            return False
        return True

    def _resolver_model(self, t: Ticket, tries: int) -> str:
        """Resolver tier: routing (small by default) plus one tier per failed try. A fixed role model wins."""
        if self.cfg.roles["resolver"].model != "auto":
            return self.cfg.roles["resolver"].model
        return self.cfg.models.model(TIERS[self._tier_index(t, "resolver", extra=tries)])

    def _resolver_tickets(self, m: Ticket, base_ids: list[str]) -> str:
        """ctx/tickets.md for the resolver: goal + acceptance criteria of both sides, nothing else."""
        parts = ["# Tickets on both sides of the conflict\n",
                 f"## Being merged (MERGE_HEAD side): {m.id} · {m.title}\n",
                 conflicts.goal_sections(m.body) or "(no goal written)", ""]
        for bid in base_ids:
            if bid == m.id:
                continue
            try:
                b = self.board.get(bid)
            except KeyError:
                parts += [f"## Already on the base branch (HEAD side): {bid}\n", "(ticket not on the board)", ""]
                continue
            parts += [f"## Already on the base branch (HEAD side): {b.id} · {b.title}\n",
                      conflicts.goal_sections(b.body) or "(no goal written)", ""]
        if not [b for b in base_ids if b != m.id]:
            parts += ["## Already on the base branch (HEAD side)\n",
                      "No ticket found for the base-side commits (a change made outside koi).", ""]
        return "\n".join(parts) + "\n"

    def _resolver_failed(self, t: Ticket, problem: str, retry: bool = True, output: str = "") -> None:
        """Count a failed resolver try (nothing was pushed); retry the merge: next tier, then the programmer."""
        key = f"resolver:{t.id}"
        state = json.loads(self.store.get(key) or "{}")
        tries = int(state.get("tries") or 0) + 1
        self.store.set(key, json.dumps({"tries": tries}))
        self.board.update(t.id, log=f"resolver: {problem} (try {tries} of {RESOLVER_TRIES}); nothing was pushed")
        self._conflict_event(t.id, "resolver", list(state.get("files") or []), f"failed: {problem}")
        if output:
            self.store.event("conflict", f"verify output: {output[-500:]}", t.id)
        if not retry:
            return
        try:
            trigger = self.board.get(str(state.get("trigger") or t.id))
        except KeyError:
            trigger = t
        if trigger.status == "ready_to_merge":
            self.merge(trigger)

    def _check_resolution(self, ws: Path, state: dict) -> str | None:
        """None when the resolver left one merge commit (base, branch) without markers, else the problem."""
        if not (ws / ".git").exists():
            return "the merge workspace is gone"
        files = [str(f) for f in state.get("files") or []]
        if gitops.merging(ws):
            if gitops.unmerged_files(ws):
                return "conflicts left unresolved: " + ", ".join(gitops.unmerged_files(ws))
            gitops.git("add", "-u", cwd=ws)
            gitops.conclude_merge(ws)  # resolved and staged but not committed: finish it
        for f in files:
            p = ws / f
            if p.is_file() and conflicts.has_markers(p.read_text(errors="replace")):
                return f"conflict markers left in {f}"
        parents = gitops.git("rev-list", "--parents", "-n", "1", "HEAD", cwd=ws).split()[1:]
        if parents != [state["pre"]["base"], state["theirs"]]:
            return "the merge was not finished as one merge commit of the base and the branch"
        return None

    def _finish_resolver(self, run, t: Ticket, stats: StreamStats, result: dict, interrupted: bool,
                         timed_out: bool, lost: bool) -> None:
        """A resolver run ended: check it, then go on with the merge in its workspace (verify, push)."""
        workdir, ws = Path(run["workdir"]), Path(run["workdir"]) / "repo"
        out = workdir / "out"
        key = f"resolver:{t.id}"
        state = json.loads(self.store.get(key) or "{}")
        limit_hit = stats.is_error and (LIMIT_TEXT.search(stats.text) or LIMIT_TEXT.search(_tail(out / "stderr.log")))
        if interrupted or limit_hit or (lost and not timed_out and not self._lost_too_often(t.id, "resolver")):
            # not the resolver's fault: same tier, retried later
            self.store.update_run(run["id"], status="interrupted", outcome="limit" if limit_hit else "stopped")
            self.store.set(key, json.dumps({"tries": int(state.get("tries") or 0)}))
            self.board.update(t.id, log=f"resolver: run {run['id']} interrupted; the merge is retried later")
            if limit_hit:
                gate = self.budget.gate(fresh=True)
                self._pause_for(f"usage limit hit ({gate.reason})", gate.resume_at)
            return
        ok = not stats.is_error and result.get("status") == "success"
        if timed_out:
            outcome, reason = "timeout", f"timed out after {self.cfg.limits.run_timeout_min} min"
        elif not result:
            outcome, reason = "no_result", f"no result.json ({stats.subtype or 'no output'})"
        else:
            outcome, reason = str(result.get("status")), str(result.get("summary") or "")
        problem = None if ok else f"run {run['id']} {outcome}: {reason}"
        if ok and state.get("run") != run["id"]:
            problem = "no merge state for this run"
        if ok and not problem:
            try:
                problem = self._check_resolution(ws, state)
            except gitops.GitError as e:
                problem = f"could not check the resolution: {e}"
        self.store.update_run(run["id"], status="finished" if not problem else "failed",
                              outcome=outcome if ok and not problem else ("bad_resolution" if ok else outcome))
        self.store.event("run_finished", f"resolver run {run['id']}: {outcome} (${stats.cost_usd:.2f})", t.id)
        self._count_resolver_run(t.id, runs=0, cost=stats.cost_usd or 0.0)
        self._record_human_actions(t, "resolver", result)
        self._file_followups(run["id"], result)
        members = []
        for mid in state.get("members") or []:
            try:
                members.append(self.board.get(mid))
            except KeyError:
                pass
        if len(members) != len(state.get("members") or [None]) or any(m.status != "ready_to_merge" for m in members):
            self.store.set(key, None)
            self.board.update(t.id, log="resolver: the tickets changed while it ran; the merge starts over later")
            return
        if problem:
            self._resolver_failed(t, problem)
            return
        extra = conflicts.extra_changes(ws, state["pre"])
        diff = gitops.git("show", "--cc", "--format=", "HEAD", cwd=ws, check=False)[-20000:]
        resolved = dict(state.get("resolved") or {})
        resolved[t.id] = {"how": "resolver", "extra": extra, "diff": diff, "files": state.get("files") or [],
                          "base_ids": state.get("base_ids") or []}
        self._record_pair(t.id, list(state.get("base_ids") or []), list(state.get("files") or []))
        self._conflict_event(t.id, "resolver", list(state.get("files") or []),
                             f"run={run['id']} model={run['model']} cost=${stats.cost_usd:.2f} "
                             f"tries={int(state.get('tries') or 0) + 1} extra={'yes' if extra else 'no'}")
        self.store.set(key, json.dumps({"tries": int(state.get("tries") or 0), "files": state.get("files") or []}))
        g = self.cfg.git
        remote = g.remote if gitops.has_remote(self.cfg.repo, g.remote) else None
        try:
            trigger = self.board.get(str(state.get("trigger") or t.id))
            self._merge_from(trigger, members, ws, int(state["at"]) + 1, remote, resolved)
        except gitops.GitError as e:
            self.notify(f"{t.id}: auto-merge failed after the conflict was resolved, will retry: {e}", t.id,
                        kind="error")

    def _note_resolution_extra(self, tid: str, r: dict, sha: str) -> None:
        """The resolver changed lines outside the conflict hunks: tell the human and leave the resolution diff
        as a handoff on the merged ticket and the base-side tickets (the merge is final, nothing is blocked)."""
        files = ", ".join(r.get("extra") or [])
        text = (f"# {tid} · coordinator\n## Resolution diff\nkoi's conflict resolver changed lines outside the "
                f"conflict hunks while merging {tid} ({sha[:12]}): {files}. resolution_extra=True. "
                "Review it; the merge is already in.\n\n```diff\n" + str(r.get("diff") or "") + "\n```\n")
        for oid in [tid] + [b for b in r.get("base_ids") or [] if b != tid]:
            try:
                self.board.get(oid)
            except KeyError:
                continue
            self.board.add_handoff(oid, "coordinator", text.replace(f"# {tid} ·", f"# {oid} ·", 1))
        self.board.update(tid, resolution_extra=True, log=f"resolver changed lines outside the conflict: {files}")
        self.store.event("conflict", f"resolution_extra=True files={files}", tid)
        self.notify(f"{tid}: the conflict resolver changed lines outside the conflict ({files}); "
                    "the resolution diff is in its handoffs for review", tid, kind="conflict")

    # ------------------------------------------------------ integrate early
    def integrate_early(self, merged_ids: list[str] | None = None, only: list[str] | None = None,
                        wait: bool = True) -> dict[str, str]:
        """Merge the work branch INTO every other in-flight ticket branch (no AI, never forced, never rebased).

        Tickets with a running agent are skipped (their workspace owns the branch) and remembered in the
        `integrate_pending` state key; `finish_run` retries them when their run ends. `only` limits the pass
        to those ticket ids. With `wait=False` the git work goes to the background pool (`refresh:<id>`,
        `poll_background` applies it) and a ticket's result is "queued" (or "busy"/"running" as below).
        Returns {ticket id: "clean" | "conflict" | "uptodate" | "busy" | "error" | "queued"}."""
        g, repo = self.cfg.git, self.cfg.repo
        if not g.integrate_early:
            return {}
        skip = set(merged_ids or [])
        busy = {r["ticket_id"] for r in self.store.active_runs()}
        pending = set(json.loads(self.store.get("integrate_pending") or "[]"))
        remote = g.remote if gitops.has_remote(repo, g.remote) else None
        base = gitops.base_ref(repo, g.remote, g.work_branch)
        results: dict[str, str] = {}
        for t in self.board.tickets():
            branch = t.meta.get("branch")
            if (t.id in skip or (only is not None and t.id not in only) or t.status not in integrate_statuses(self.cfg.workflow)
                    or self._hotfix_lane(t) or not branch or not gitops.ref_exists(repo, f"refs/heads/{branch}")):
                if only is not None and t.id in only:
                    pending.discard(t.id)
                continue
            if t.id in busy:
                pending.add(t.id)
                results[t.id] = "busy"
                continue
            if t.id in self._refreshing:  # one refresh per ticket at a time
                results[t.id] = "queued"
                continue
            if not wait:
                pending.discard(t.id)
                results[t.id] = "queued" if self._submit_refresh(t, branch, base, remote if g.push else None) else "error"
                continue
            pending.discard(t.id)
            results[t.id] = self._integrate_one(t, branch, base, remote if g.push else None)
        self.store.set("integrate_pending", json.dumps(sorted(pending)) if pending else None)
        return results

    def refresh_inflight(self, wait: bool = True) -> dict[str, str]:
        """Idle job (called by the idle-jobs runner, T-145): fetch, then merge the work branch into every
        in-flight ticket branch. No AI, no rebase, no force; conflicts only set `conflict_with_base`."""
        if not self.cfg.git.integrate_early:
            return {}
        if wait:
            self._startup_refreshed = True  # this pass is the refresh; no second one in the background
        t0 = time.monotonic()
        try:
            self.sync_remote(force=True)
            res = self.integrate_early(wait=wait)
        except Exception as e:
            routines.report(self, "branch_refresh", False, f"refresh failed: {e}")
            raise
        routines.report(self, "branch_refresh", True, f"{len(res)} branches refreshed", time.monotonic() - t0)
        return res

    def git_cleanup(self, dry_run: bool = False) -> dict:
        """Idle job (called by the idle-jobs runner, T-145): delete merged koi/T-* branches, prune, gc."""
        g, repo = self.cfg.git, self.cfg.repo
        open_ids = {t.id for t in self.board.tickets() if t.status not in ("done", "dropped")}
        active = self.store.active_runs()
        busy = {Path(r["workdir"]) for r in active if "workdir" in r.keys() and r["workdir"]}
        res = gitclean.cleanup(
            repo, g.remote, gitops.base_ref(repo, g.remote, g.work_branch),
            {g.work_branch, g.release_branch, g.base_branch}, self.cfg.runs_dir,
            open_ids | {r["ticket_id"] for r in active}, busy, push=g.push, dry_run=dry_run)
        self.store.event("git_cleanup", f"branches={res['branches']} dirs={res['dirs']} errors={len(res['errors'])}")
        if res["errors"]:
            self.notify("git cleanup problems: " + "; ".join(res["errors"][:3]), kind="error", push=False)
        return res

    def _integrate_git(self, t_id: str, branch: str, base: str) -> tuple[str, str]:
        """The git work of a refresh (safe off the engine thread): merge `base` into `branch` in a scratch ws."""
        g, repo = self.cfg.git, self.cfg.repo
        ws = self.cfg.runs_dir / f"integrate-{t_id}"
        shutil.rmtree(ws, ignore_errors=True)
        try:
            return gitops.update_branch(repo, ws, branch, base,
                                        f"{t_id}: merge {g.work_branch} into {branch} (koi integrate early)")
        finally:
            shutil.rmtree(ws, ignore_errors=True)

    def _submit_refresh(self, t: Ticket, branch: str, base: str, remote: str | None) -> bool:
        self._refreshing[t.id] = {"branch": branch, "remote": remote}
        if not self.background.submit(f"refresh:{t.id}", lambda: self._integrate_git(t.id, branch, base),
                                      label="branch refresh", ticket_id=t.id):
            self._refreshing.pop(t.id, None)
            return False
        return True

    def _finish_refresh(self, fin) -> None:
        ctx = self._refreshing.pop(fin.ticket_id or "", None)
        if ctx is None:  # cancelled by shutdown
            return
        try:
            t = self.board.get(fin.ticket_id)
            if fin.error is not None:
                if isinstance(fin.error, gitops.GitError):
                    self.store.event("integrate_error",
                                     f"could not update {ctx['branch']} with {self.cfg.git.work_branch}: {fin.error}", t.id)
                    return
                raise fin.error
            status, info = fin.result
            self._integrate_apply(t, ctx["branch"], ctx["remote"], status, info)
        except (KeyError, BrokenTicketError):
            pass
        except Exception as e:  # noqa: BLE001 - a refresh never stops the loop
            self.store.event("integrate_error", f"updating the branch failed: {e}", fin.ticket_id)

    def _integrate_one(self, t: Ticket, branch: str, base: str, remote: str | None) -> str:
        try:
            status, info = self._integrate_git(t.id, branch, base)
        except gitops.GitError as e:
            self.store.event("integrate_error", f"could not update {branch} with {self.cfg.git.work_branch}: {e}", t.id)
            return "error"
        return self._integrate_apply(t, branch, remote, status, info)

    def _integrate_apply(self, t: Ticket, branch: str, remote: str | None, status: str, info: str) -> str:
        """Record a refresh result: board update, handoff, push (engine thread)."""
        g, repo = self.cfg.git, self.cfg.repo
        if status == "conflict":
            files = ", ".join(info.split())
            if not t.meta.get("conflict_with_base"):
                self.board.update(t.id, conflict_with_base=True,
                                  log=f"branch conflicts with {g.work_branch} ({files}); left unchanged")
                self.store.event("integrate_conflict", f"{branch} conflicts with {g.work_branch}: {files}", t.id)
            # no merge from here (T-307): the resolver starts only when the ticket is the head of the merge queue
            return status
        changes = {"conflict_with_base": False} if t.meta.get("conflict_with_base") else {}
        if status == "uptodate":
            if changes:
                self.board.update(t.id, **changes)
            return status
        self.board.update(t.id, integrated=info[:12], **changes,
                          log=f"branch updated with {g.work_branch} ({info[:12]})")
        self.board.add_handoff(t.id, "coordinator", (
            f"# {t.id} · coordinator\n## Branch updated\nkoi merged the latest {g.work_branch} into {branch} "
            f"({info[:12]}) so you work on fresh code. Your checkout already contains it; nothing to do. "
            "The ticket status did not change.\n"))
        self.store.event("integrated", f"{branch} updated with {g.work_branch} ({info[:12]})", t.id)
        if remote and gitops.ref_exists(repo, f"refs/remotes/{remote}/{branch}"):
            try:
                gitops.push(repo, remote, branch, force_with_lease=False)
            except gitops.GitError as e:
                self.store.event("integrate_error", f"push of updated {branch} failed: {e}", t.id)
        return status

    def _merge_order(self, base: str) -> list[Ticket]:
        """Ready tickets in the order they are merged: bugs/hotfixes, then clean merges, then conflicted ones
        (board order within each group), so one conflict waiting for the resolver starves nobody."""
        ready = [t for t in self.board.tickets() if t.status == "ready_to_merge" and t.meta.get("branch")]
        for gone in set(self._parked_merge) - {t.id for t in ready}:
            self._unpark_merge(gone)
        if len(ready) < 2:
            return ready

        def rank(t: Ticket) -> int:
            if self._resolver_budget_spent(t.id):
                return -1  # resolver budget spent: lands next, without a resolver (T-307)
            urgent = t.kind == "bug" or self._hotfix_lane(t)
            conflicted = (t.id in self._parked_merge
                          or gitops.merges_cleanly(self.cfg.repo, t.meta["branch"], self._base_ref(t)) is False)
            return (0 if urgent else 1) * 2 + (1 if conflicted else 0)
        ordered = sorted(ready, key=rank)
        for a, b, _ in self._pingpong_pairs():  # land ping-pong pairs back-to-back (T-308)
            ids = [t.id for t in ordered]
            if a in ids and b in ids:
                i, j = sorted((ids.index(a), ids.index(b)))
                ordered.insert(i + 1, ordered.pop(j))
        return ordered

    def sync_remote(self, force: bool = False) -> None:
        now = dt.datetime.now(dt.timezone.utc)
        if not force and now - self._last_remote_sync < dt.timedelta(minutes=self.cfg.limits.remote_sync_minutes):
            return
        self._last_remote_sync = now
        g = self.cfg.git
        if gitops.has_remote(self.cfg.repo, g.remote):
            try:
                gitops.fetch_remote(self.cfg.repo, g.remote)
            except gitops.GitError as e:
                self.store.event("error", f"fetch failed: {e}")
        base = gitops.base_ref(self.cfg.repo, g.remote, g.work_branch)
        remote_ok = gitops.has_remote(self.cfg.repo, g.remote)
        for t in self._merge_order(base):
            if t.status == "ready_to_merge" and t.meta.get("branch"):
                try:
                    t = self.board.get(t.id)  # a group merge earlier in this loop may have finished it
                except (KeyError, BrokenTicketError):
                    continue
                if t.status != "ready_to_merge" or not t.meta.get("branch"):
                    continue
                branch = t.meta["branch"]
                if gitops.is_merged(self.cfg.repo, branch, self._base_ref(t), t.id):
                    self._judge_merged(t.id)
                    self._unpark_merge(t.id)
                    self.board.update(t.id, status="done", log="merged")
                    if (why := self._blocking_why(t.id)):
                        self._needs_human(self.board.get(t.id), why, return_to="done")
                    self.notify(f"{t.id} “{t.title}” merged ✔", t.id, kind="done", push=False)
                    if not self._hotfix_lane(t):  # a hotfix is released on its own, not with the next release
                        self._note_unreleased(t.id)
                    self.apply_brain(t)
                elif self.ship_state(t)[1]:
                    continue  # waits for its ships_with partners
                elif g.auto_merge:
                    if t.id in self._parked_merge and self._resolver_blocker():
                        continue  # still waiting for the resolver: the others go first
                    self.merge(t)  # an earlier auto-merge did not finish: try again
                elif g.push and remote_ok and not gitops.ref_exists(self.cfg.repo, f"refs/remotes/{g.remote}/{branch}"):
                    self.publish(t)  # an earlier push failed (e.g. no access yet): try again
        self._check_conflicts(base)
        if not self._startup_refreshed:  # after a restart: bring the in-flight branches up to date, in the background
            self._startup_refreshed = True
            try:
                res = self.integrate_early(wait=False)
                routines.report(self, "branch_refresh", True, f"startup refresh: {len(res or {})} branches")
            except Exception as e:  # noqa: BLE001
                self.store.event("integrate_error", f"refreshing in-flight branches failed: {e}")
                routines.report(self, "branch_refresh", False, f"refreshing in-flight branches failed: {e}")

    def _check_conflicts(self, base: str) -> None:
        """Send tickets whose branch no longer merges onto the base back to the programmer."""
        busy = {r["ticket_id"] for r in self.store.active_runs()}
        for t in self.board.tickets():
            branch = t.meta.get("branch")
            if (t.status not in ("review", "testing", "ready_to_merge") or not branch or t.id in busy
                    or not gitops.ref_exists(self.cfg.repo, f"refs/heads/{branch}")):
                continue
            lane = self._hotfix_lane(t)
            if self.cfg.git.auto_merge and self.cfg.limits.conflict_resolver and not lane:
                continue  # merge() handles it (rules, resolver, then the programmer), also for review/testing
            onto = self.cfg.git.release_branch if lane else self.cfg.git.work_branch
            ref = self._base_ref(t) if lane else base
            if gitops.merges_cleanly(self.cfg.repo, branch, ref) is False:
                try:
                    sha = gitops.git("rev-parse", ref, cwd=self.cfg.repo)
                except gitops.GitError:
                    sha = None
                self._conflict(t, f"branch {branch} no longer merges cleanly onto {onto}: "
                                  f"programmer, rebase onto {onto} (in your workspace it is also called "
                                  "origin/main) and resolve the conflicts", sha)
                self.notify(f"{t.id} “{t.title}” conflicts with {onto}; sent back to rebase",
                            t.id, kind="conflict", push=False)

    # --------------------------------------------------------------- release
    def _note_unreleased(self, tid: str) -> None:
        ids = self._unreleased_ids()
        if tid not in ids:
            self.store.set("unreleased_tickets", json.dumps(ids + [tid]))
        self.store.set("release_last_merge_at", _now())

    def _ticket_or_none(self, tid: str):
        try:
            return self.board.get(tid)
        except (KeyError, BrokenTicketError):
            return None

    def _unreleased_ids(self) -> list[str]:
        try:
            ids = json.loads(self.store.get("unreleased_tickets") or "[]")
        except json.JSONDecodeError:
            return []
        return [str(i) for i in ids] if isinstance(ids, list) else []

    def unreleased_tickets(self) -> list[Ticket]:
        """Done tickets merged since the last release, in merge order."""
        out = []
        for tid in self._unreleased_ids():
            try:
                t = self.board.get(tid)
            except (KeyError, BrokenTicketError):
                continue  # a broken file is reported by the board scan, not here
            if t.status == "done":
                out.append(t)
        return out

    def release(self, version: str | None = None, by: str = "manual") -> str:
        """Release the work branch: merge back release-branch hotfixes, bump versions, roll the changelog,
        with a work branch: one `--no-ff` merge commit `Release vX.Y.Z` on the release branch, verify, tag, push both branches. Never forces.

        Everything happens in a fresh workspace; nothing is published unless every step succeeded.
                Only one release runs per project (a lock file); a second caller gets release_mod.ReleaseBusy.
        Returns the version. Raises release_mod.ReleaseError or gitops.GitError.
        """
        from koi import release as release_mod

        g = self.cfg.git
        lock = release_mod.ReleaseLock(self.cfg.release_lock_path, by, (g.verify_timeout_min + 30) * 60)
        with lock:  # not held over the notify and the self-update (that may exec koi with this pid)
            if lock.stale_reason:
                self.store.event("release_lock_stale", lock.stale_reason)
            new_version, tag, included = self._release_locked(version)
        work, rel = g.work_branch, g.release_branch
        ids = [t.id for t in self.unreleased_tickets() if t.id in included]
        for i in ids:
            self._mirror_notify(i, "released")
        self.store.set("unreleased_tickets", json.dumps([i for i in self._unreleased_ids() if i not in included]))
        self.store.set("release_failed_at", None)
        self.store.set("release_failed_msg", None)
        self.store.set("release_blocked_since", None)
        where = f"{work} merged into {rel}" if work != rel else f"tagged on {rel}"
        self.notify(f"{self.cfg.name} released {tag} ({where})"
                    + (f": {', '.join(ids)}" if ids else ""), kind="release")
        if g.self_update and work != rel:  # koi itself: the release branch is what koi runs
            self._self_update_after_release(tag)
        return new_version

    def _release_locked(self, version: str | None) -> tuple[str, str, list[str]]:
        """The release itself, in a workspace of its own; the caller holds the release lock."""
        from koi import release as release_mod

        g, repo = self.cfg.git, self.cfg.repo
        work, rel = g.work_branch, g.release_branch
        remote = g.remote if gitops.has_remote(repo, g.remote) else None
        for old in [self.cfg.runs_dir / "release", *self.cfg.runs_dir.glob("release-*")]:
            shutil.rmtree(old, ignore_errors=True)  # leftovers: only the lock holder releases
        ws = self.cfg.runs_dir / f"release-{os.getpid()}-{uuid.uuid4().hex[:8]}"
        included = self._unreleased_ids()
        try:
            if remote:
                gitops.fetch_remote(repo, remote)
            gitops.ensure_work_branch(repo, remote, work, rel)
            work_ref = gitops.base_ref(repo, g.remote, work)
            author, tr = self._identity([self._ticket_or_none(i) for i in included],
                                        lead=coauthor.project_human(repo, g.co_author), release=True)
            gitops.prepare_workspace(repo, ws, work_ref, None, tr, author)
            rel_sha = gitops.git("rev-parse", "HEAD", cwd=ws)
            if work != rel:
                rel_ref = gitops.base_ref(repo, g.remote, rel)
                if not gitops.ref_exists(repo, rel_ref):
                    raise release_mod.ReleaseError(f"release branch {rel} does not exist")
                gitops.git("fetch", "-q", str(repo), f"+{rel_ref}:refs/koi/release", cwd=ws)
                rel_sha = gitops.git("rev-parse", "refs/koi/release", cwd=ws)
                if gitops.unreleased_commits(ws, "refs/koi/release", "HEAD"):  # hotfix on the release branch
                    label = gitops.last_tag(repo, rel_sha) or rel_sha[:7]
                    ok, info = gitops.merge_into_workspace(ws, "refs/koi/release",
                                                           f"Merge {rel} ({label}) into {work}")
                    if not ok:
                        raise release_mod.ReleaseError(
                            f"{rel} has commits {work} lacks and they conflict with {work}; merge {rel} into "
                            f"{work} by hand, then release again. Conflicting files:\n{info}")
            last = gitops.last_tag(repo)
            since = "refs/koi/release" if work != rel else (f"refs/tags/{last}" if last else None)
            if since and not gitops.unreleased_commits(ws, "HEAD", since):
                raise release_mod.ReleaseError(f"nothing to release: {work} has no commits since the last release")
            changelog = ws / "CHANGELOG.md"
            if not changelog.is_file():
                raise release_mod.ReleaseError("nothing to release: there is no CHANGELOG.md")
            text = changelog.read_text()
            tag_text = gitops.git("show", f"refs/tags/{last}:CHANGELOG.md", cwd=repo, check=False) if last else ""
            text, moved = release_mod.repair_changelog(text, tag_text)
            for tid in gitops.merged_ticket_ids(ws, "HEAD", since):  # merged per git, missing from the list
                t = self._ticket_or_none(tid)
                if t and t.status == "done" and tid not in included:
                    included.append(tid)
            generated: list[str] = []
            if not release_mod.unreleased_lines(text):  # merged without a changelog line: use the titles
                for tid in included:
                    t = self._ticket_or_none(tid)
                    if t:
                        generated.append(f"- {t.title} ({t.id})")
                if generated:
                    text = release_mod.add_unreleased(text, generated)
            if moved or generated:
                self.store.event("changelog_repair", f"moved {len(moved)} line(s) to Unreleased, generated {len(generated)}")
            new_version = release_mod.next_version(text, last, version)
            tag = f"v{new_version}"
            if gitops.ref_exists(repo, f"refs/tags/{tag}") or (
                    remote and gitops.git("ls-remote", "--tags", remote, f"refs/tags/{tag}", cwd=repo)):
                raise release_mod.ReleaseError(f"tag {tag} already exists")
            changelog.write_text(release_mod.roll_changelog(text, new_version, dt.date.today().isoformat()))
            release_mod.bump_files(ws, new_version)
            gitops.git("add", "-A", cwd=ws)
            split = work != rel
            gitops.git("commit", "-q", "-m", f"Release prep {tag}" if split else f"Release {tag}", cwd=ws)
            work_tip = gitops.git("rev-parse", "HEAD", cwd=ws)
            notes = release_mod.section_text(changelog.read_text(), new_version)
            partial = self._partial_release_lines(included)
            if partial:
                notes = (notes + "\n\n" if notes else "") + "Partly finished ideas:\n\n" + "\n".join(partial)
            if split:  # ONE merge commit on the release branch: first-parent history = list of releases
                if not gitops.is_ancestor(ws, rel_sha, "HEAD"):
                    raise release_mod.ReleaseError(f"release branch {rel} is not an ancestor of {work}")
                gitops.git("checkout", "-q", "--detach", "refs/koi/release", cwd=ws)
                message = f"Release {tag}\n\n{notes}" if notes else f"Release {tag}"
                ok, info = gitops.merge_into_workspace(ws, work_tip, message)
                if not ok:
                    raise release_mod.ReleaseError(f"could not merge {work} into {rel} for the release: {info}")
            if g.verify_command:
                # same CPUs and xdist as a merge verify (the whole suite, not related-first): serial on an
                # agent's CPUs this took ~9 min on koi itself
                cmd, cpus = self._verify_plan(ws, related=False)
                code, output = self.runner.run_command(ws, cmd, g.verify_timeout_min * 60, cpus=cpus)
                problem = runner_health.infra_result(code, output) if code != 0 and self.cfg.runner.kind == "docker" else None
                if problem is not None:
                    self._runner_infra(problem, None)
                    raise release_mod.ReleaseError(f"Docker cannot start containers: {problem.reason}")
                if code != 0:
                    raise release_mod.ReleaseError(f"`{g.verify_command}` failed on the release (exit {code}); "
                                                   f"nothing was published.\n{output[-1500:]}")
            gitops.git("tag", "-a", tag, "-m", f"Release {tag}\n\n{notes}" if notes else f"Release {tag}", cwd=ws)
            sha = gitops.git("rev-parse", "HEAD", cwd=ws)
            self._publish_release(ws, sha, tag, remote, [work] if work == rel else [rel, work])
        finally:
            shutil.rmtree(ws, ignore_errors=True)
        return new_version, tag, included

    def _partial_release_lines(self, included: list[str]) -> list[str]:
        """`part N of M of T-x` lines for released tickets whose parent idea still has open children."""
        from koi import release as release_mod

        try:
            everything = self.board.tickets()
        except Exception:  # noqa: BLE001 - release notes are optional
            return []
        counts: dict[str, list[int]] = {}
        parents: dict[str, str | None] = {}
        for t in everything:
            parent = t.meta.get("parent")
            parent = str(parent) if parent else None
            parents[t.id] = parent
            if parent and t.status != "dropped":
                c = counts.setdefault(parent, [0, 0])
                c[1] += 1
                c[0] += t.status == "done"
        pairs = [(i, parents.get(i)) for i in included]
        return release_mod.partial_notes(pairs, {k: (v[0], v[1]) for k, v in counts.items()})

    def self_update_ready(self, tag: str) -> bool:
        """True when koi's checkout is on the release branch and exactly at `tag` (no notify)."""
        repo, rel = self.cfg.repo, self.cfg.git.release_branch
        head = gitops.git("rev-parse", "HEAD", cwd=repo, check=False)
        tagged = gitops.git("rev-list", "-n1", f"refs/tags/{tag}", cwd=repo, check=False)
        return bool(gitops.current_branch(repo) == rel and head and head == tagged)

    def _self_update_after_release(self, tag: str) -> None:
        """koi's own checkout follows the release branch: if it is on it (and now at the release), restart."""
        if self.self_update_ready(tag):
            self.self_updated = True
        else:
            rel = self.cfg.git.release_branch
            self.notify(f"{self.cfg.name}: released {tag}, but koi's checkout is not on {rel} at the release "
                        f"(or has local changes), so koi did not restart; update it by hand.", kind="release_failed")

    def _publish_release(self, ws: Path, sha: str, tag: str, remote: str | None, branches: list[str]) -> None:
        """Bring the release commit and tag into the host repo and move the branches; one atomic push."""
        repo = self.cfg.repo
        ref = f"refs/koi/publish/{tag}"  # per tag: never shared with another publish
        gitops.git("fetch", "-q", str(ws), f"+{sha}:{ref}", f"refs/tags/{tag}:refs/tags/{tag}", cwd=repo)
        try:
            if remote:
                # plain push (no +, no lease): the remote refuses anything but a fast-forward; all or nothing
                gitops.git("push", "-q", "--atomic", remote,
                           *[f"{ref}:refs/heads/{b}" for b in branches], f"refs/tags/{tag}", cwd=repo)
                gitops.fetch_remote(repo, remote)
                for b in branches:
                    gitops.fast_forward_checkout(repo, remote, b)
            else:
                for b in branches:
                    gitops.advance_local_branch(repo, b, ref)
        except gitops.GitError:
            gitops.git("tag", "-d", tag, cwd=repo, check=False)
            raise
        finally:
            gitops.git("update-ref", "-d", ref, cwd=repo, check=False)

    def _release_idle(self, everything: list) -> tuple[bool, bool]:
        """(idle, blocked_long): no ticket in an open status; only needs_human ones left and the newest is old."""
        open_status = {"backlog", "planned", "in_progress", "review", "testing", "merging"}
        if any(t.status in open_status for t in everything):
            return False, False
        hours = self.cfg.git.release_idle_blocked_hours
        stuck = [t for t in everything if t.status == "needs_human"]
        if not stuck:
            return True, False
        if not hours:
            return False, False
        newest = None
        for t in stuck:
            raw = t.meta.get("updated")
            try:
                when = raw if isinstance(raw, dt.datetime) else dt.datetime.fromisoformat(str(raw))
            except ValueError:
                continue
            newest = when if newest is None or when > newest else newest
        if newest is None:
            return False, False
        return False, dt.datetime.now(newest.tzinfo) - newest >= dt.timedelta(hours=hours)

    def _release_inputs(self) -> tuple[list, list[str], dict[str, list[str]], int, str, bool, bool]:
        """(tickets, unreleased changelog lines, open children by parent, commits, work-branch sha, idle,
        blocked_long)."""
        from koi import release as release_mod

        g, repo = self.cfg.git, self.cfg.repo
        pending = self.unreleased_tickets()
        try:
            g_since = (f"refs/heads/{g.release_branch}" if g.work_branch != g.release_branch
                       else (f"refs/tags/{self._last_tag()}" if self._last_tag() else None))
            have = {t.id for t in pending}
            for tid in gitops.merged_ticket_ids(repo, f"refs/heads/{g.work_branch}", g_since):
                t = self._ticket_or_none(tid)
                if t and t.status == "done" and tid not in have:
                    pending.append(t)
                    have.add(tid)
        except gitops.GitError:
            pass
        everything = self.board.tickets()
        by_id = {t.id: t for t in everything}
        open_children: dict[str, list[str]] = {}
        for t in everything:
            parent = t.meta.get("parent")
            if parent and t.status != "done":
                open_children.setdefault(str(parent), []).append(t.id)
        tickets = []
        for t in pending:
            pend = [p for p in t.ships_with if p in by_id and by_id[p].status != "done"]
            parent = t.meta.get("parent")
            tickets.append(release_mod.ReleaseTicket(t.id, t.title, str(parent) if parent else None, t.touches, pend, t.kind))
        ref = f"refs/heads/{g.work_branch}"
        sha = gitops.git("rev-parse", "--verify", "-q", ref, cwd=repo, check=False)
        lines: list[str] = []
        commits = 0
        if sha:
            text = gitops.git("show", f"{ref}:CHANGELOG.md", cwd=repo, check=False)
            lines = release_mod.unreleased_lines(text)
            since = (f"refs/heads/{g.release_branch}" if g.work_branch != g.release_branch
                     else (f"refs/tags/{self._last_tag()}" if self._last_tag() else None))
            if since and gitops.ref_exists(repo, since):
                commits = len(gitops.unreleased_commits(repo, ref, since))
        idle, blocked_long = self._release_idle(everything)
        return tickets, lines, open_children, commits, sha, idle, blocked_long

    def _last_tag(self) -> str | None:
        try:
            return gitops.last_tag(self.cfg.repo)
        except Exception:
            return None

    def _ask_release_model(self, tickets: list, lines: list[str], prompt: str) -> tuple[bool, str]:
        """Ask the small model (injectable: `self.release_model_fn(prompt, model) -> text`). Any failure: no."""
        from koi import release as release_mod

        try:
            fn = self.release_model_fn or release_mod.ask_model
            answer = release_mod.parse_answer(fn(prompt, self.cfg.models.small))
        except Exception as e:  # timeouts, missing CLI, bad JSON: never release on an error
            return False, f"model call failed ({type(e).__name__}); waiting"
        if answer is None:
            return False, "model answer not understood; waiting"
        return answer

    def _decide_release(self) -> tuple[Any, bool]:
        """(decision, changed): the rules (and the model when unsure); `changed` = the inputs differ from last time."""
        import hashlib

        from koi import release as release_mod

        g = self.cfg.git
        tickets, lines, open_children, commits, sha, idle, blocked_long = self._release_inputs()
        settled = self._release_settled()
        key = hashlib.sha1(json.dumps([[t.id, t.ships_pending, t.parent, t.kind] for t in tickets], default=str).encode()
                           + json.dumps([lines, open_children, commits, sha, g.release, g.release_every,
                                         g.release_ask_model, idle, blocked_long, settled], sort_keys=True).encode()).hexdigest()
        last = self._last_release_decision()
        if key == self.store.get("release_decision_key") and last:
            d = release_mod.Decision(last["action"], last["reason"], bool(last.get("blocked")))
            return self._apply_max_wait(d), False
        d = release_mod.decide(tickets, lines, release_mod.ReleaseRules(g.release_every), open_children, commits,
                               idle, blocked_long, settled, g.release_debounce_minutes)
        data: dict[str, Any] = {"tickets": [f"{t.id} {t.title}" for t in tickets], "lines": lines[:40],
                                "open_children": open_children, "commits": commits}
        if d.action == "unsure":
            if not lines:
                d = release_mod.Decision("wait", "no unreleased changelog lines to judge (not asking the model)", True)
            elif g.release == "auto" and g.release_ask_model:
                prompt = release_mod.release_prompt(data["tickets"], lines)
                data["prompt"] = prompt
                yes, why = self._ask_release_model(tickets, lines, prompt)
                d = release_mod.Decision("release" if yes else "wait", f"small model: {'yes' if yes else 'no'}, {why}",
                                         not yes)
            else:
                d = release_mod.Decision("wait", d.reason + " (not asking the model)", True)
        self.store.set("release_decision_key", key)
        self.store.set("release_last_decision", json.dumps({"at": _now(), "action": d.action, "reason": d.reason,
                                                            "blocked": d.blocked}))
        self.store.event("release_check", f"{d.action}: {d.reason}")
        self._decide("release", d.action, d.reason, data=data)
        return self._apply_max_wait(d), True

    def _release_settled(self) -> bool:
        """The last merge is at least `git.release_debounce_minutes` old (no timestamp or 0 minutes: settled)."""
        minutes = self.cfg.git.release_debounce_minutes
        at = self.store.get("release_last_merge_at")
        if not minutes or not at:
            return True
        try:
            then = dt.datetime.fromisoformat(at)
        except ValueError:
            return True
        return dt.datetime.now(dt.timezone.utc) - then >= dt.timedelta(minutes=minutes)

    def _apply_max_wait(self, d: Any) -> Any:
        """Track since when finished work waits without a clear signal (`release_blocked_since`: docs-only or
        unsure); after `git.release_max_wait_days` turn the wait into a release. Never applies to a ships_with
        wait. Cleared when not blocked (and after a release)."""
        from koi import release as release_mod

        if not d.blocked:
            if self.store.get("release_blocked_since"):
                self.store.set("release_blocked_since", None)
            return d
        since = self.store.get("release_blocked_since")
        if not since:
            since = _now()
            self.store.set("release_blocked_since", since)
        days = self.cfg.git.release_max_wait_days
        try:
            waited = dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(since)
        except ValueError:
            return d
        if days and waited >= dt.timedelta(days=days):
            self.store.event("release_check", f"release: blocked since {since} (max wait {days:g} days)")
            return release_mod.Decision("release", f"{d.reason}; blocked since {since}, over the {days:g} day max wait: "
                                        "releasing the finished work")
        return d

    def _last_release_decision(self) -> dict | None:
        try:
            d = json.loads(self.store.get("release_last_decision") or "null")
        except json.JSONDecodeError:
            return None
        return d if isinstance(d, dict) and "action" in d and "reason" in d else None

    def auto_release(self) -> None:
        """Decide after the work branch or the set of merged tickets changed whether to release (see
        `release.decide`); `git.release: manual` records the decision but never acts. Releasing uses a scratch
        checkout, so it may happen while agents run. A failure is retried after `remote_sync_minutes` and notified
        once per distinct error."""
        g = self.cfg.git
        if (ids := self._merges_in_flight()):
            routines.report(self, "auto_release", True, f"waiting: merge in flight ({', '.join(ids)})")
            return
        try:
            d, changed = self._decide_release()
        except (gitops.GitError, OSError) as e:
            self.store.event("release_check_error", str(e)[:300])
            routines.report(self, "auto_release", False, f"release check failed: {e}")
            return
        if g.release != "auto" or d.action != "release":
            routines.report(self, "auto_release", True, f"{d.action}: {d.reason}")
            return
        failed = self.store.get("release_failed_at")
        now = dt.datetime.now(dt.timezone.utc)
        if failed and now - dt.datetime.fromisoformat(failed) < dt.timedelta(minutes=self.cfg.limits.remote_sync_minutes):
            return  # waiting to retry: keep the last (failing) report
        from koi.release import ReleaseBusy, ReleaseError

        try:
            version = self.release(by="auto")
            self._decide("release", "released", f"released v{version}: {d.reason}", None, {"version": version})
            routines.report(self, "auto_release", True, f"released v{version}")
        except ReleaseBusy as e:  # another release (manual, button) is running: wait, do not fail
            routines.report(self, "auto_release", True, f"waiting: {e}")
        except (ReleaseError, gitops.GitError) as e:
            msg = str(e)
            routines.report(self, "auto_release", False, msg,
                            kind="code" if isinstance(e, ReleaseError) else None)  # a refused release is not an outage
            same = msg == self.store.get("release_failed_msg")
            if not same:  # log once per state change, not on every retry
                self._decide("release", "failed", msg, None, {"retry_minutes": self.cfg.limits.remote_sync_minutes})
            self.store.set("release_failed_at", now.isoformat())
            if not same:
                self.store.set("release_failed_msg", msg)
                quiet = msg.startswith("nothing to release")
                self.notify(f"{self.cfg.name}: automatic release did not happen: {msg}", kind="release_failed",
                            push=not quiet)

    def release_text(self, version: str | None = None, by: str = "manual") -> str:
        """For `koi release` and Telegram `/release`: release and say what happened, never raises."""
        from koi.release import ReleaseBusy, ReleaseError

        try:
            return f"released v{self.release(version, by=by)}"
        except ReleaseBusy as e:
            return f"release not started: {e}"
        except (ReleaseError, gitops.GitError) as e:
            self.store.event("release_failed", str(e)[:500])
            return f"release failed: {e}"

    # --------------------------------------------------------- human actions
    def retry(self, tid: str) -> Ticket:
        ops.retry(self.board, tid, workflow=self.cfg.workflow)
        return self.board.get(tid)


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def _tail(path: Path, size: int = 4000) -> str:
    try:
        return path.read_text(errors="replace")[-size:]
    except OSError:
        return ""


def _pr_body(t: Ticket, board: Board) -> str:
    parts = [f"Ticket **{t.id}**: {t.title}", "", "Built by koi 🐟 (planner → programmer → reviewer → tester).", ""]
    for h in board.handoffs(t.id)[-3:]:
        parts += [f"<details><summary>{h.stem}</summary>", "", h.read_text()[:3000], "", "</details>"]
    return "\n".join(parts)

