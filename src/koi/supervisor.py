"""The supervisor: one `koi up` process that runs every project on this machine.

- Optional total agent cap across projects (`max_agents_total` in ~/.koi/config/koi.yaml; unset = none);
  each project's own `billing.max_parallel` still applies.
- One shared SubscriptionBudget: Claude usage limits are per account, not per project. Projects that never run claude
  are not on it (`shared_budget.py`).
- Picks up new or re-enabled projects while running.
- Handles requests from the dashboard (~/.koi/state/requests/*.json) that need the host: new projects, stopping runs.
- Writes ~/.koi/state/state.json every tick for the dashboard.
- After koi merges a change to its own code (git.self_update), runs `koi update` when install.sh installed koi,
  checks the new code imports, runs it read-only against the real ~/.koi (`koi smoke`: every project loaded
  now must still load) and only then restarts itself. Otherwise it notifies (once per checkout HEAD) and keeps
  running the old code.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import signal
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

from koi import gitops, __version__, budget as budget_mod, config as config_mod, lifecycle, paths, projects as projects_mod
from koi import gone, limit_reasons, parity, pause_check, reserve, shared_budget, tool_offer, unstarted
from koi import pause as pause_mod
from koi.engine import Engine
from koi.kai import requests as kai_requests

RESTART_EXIT = 75
RESTART_WAIT_MIN = 10  # how long a restart waits for merge tests that are running
SMOKE_TIMEOUT = 60  # seconds for `koi smoke` with the new code


def _run_smoke() -> subprocess.CompletedProcess:
    """Run the new code's read-only probe against the real KOI_HOME (same interpreter and environment)."""
    return subprocess.run([sys.executable, "-m", "koi", "smoke"], capture_output=True, text=True,
                          timeout=SMOKE_TIMEOUT, env=os.environ.copy())


def _redact(text: str, extra: tuple[str, ...] = ()) -> str:
    """Hide secret values (environment and per-project) that might appear in the probe's output."""
    for value in (*(os.environ.get(k) for k in config_mod.SECRET_NAMES), *extra):
        if value and len(value) >= 4:
            text = text.replace(value, "***")
    return text


def requests_dir() -> Path:
    return paths.requests_dir()


def state_path() -> Path:
    return paths.state_json()


def pid_path() -> Path:
    return paths.pid_file()


def submit_request(kind: str, **payload) -> Path:
    """Queue work for the supervisor (used by the dashboard, which may run in a container)."""
    d = requests_dir()
    d.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    path = d / f"{stamp}-{kind}.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"type": kind, **payload}))
    tmp.replace(path)
    return path


HEARTBEAT_SECONDS = 15  # state.json is refreshed this often while a long step blocks the loop
HISTORY_MIN_SECONDS = 5  # snapshot throttle; tests patch it


class Supervisor:
    def __init__(self, only: list[str] | None = None, gcfg: config_mod.GlobalConfig | None = None,
                 engine_factory=None, usage_fetch=None, update_fn=None, smoke_fn=None):
        self.gcfg = gcfg or config_mod.load_global()
        self.only = only
        self.engines: dict[str, Engine] = {}
        self.engine_factory = engine_factory or (lambda cfg, budget: Engine(cfg, budget=budget))
        self.usage_fetch = usage_fetch
        self.update_fn = update_fn or lifecycle.update  # self-update of an install.sh install
        self.smoke_fn = smoke_fn or _run_smoke  # read-only probe of the new code before a restart
        self._restart_since: float | None = None  # when the restart that waits for merge tests was asked for
        self._smoke_failed_head: str | None = None  # checkout HEAD whose update failed the smoke test
        self.sub_budget: budget_mod.SubscriptionBudget | None = None
        self.stop_event = threading.Event()
        self.activity: str | None = None  # what the loop is doing now (shown by the dashboard while a step blocks)
        self.heartbeat_seconds = HEARTBEAT_SECONDS
        self.started = dt.datetime.now(dt.timezone.utc)
        self.last_gate = None
        self.last_gate_info: dict | None = None  # structured gate for state.json (`gate_info`)
        self._hist: dict[str, tuple[str, float]] = {}  # project -> (refs fingerprint, last write)
        self._known_projects: set[str] = set()
        self.restart_requested = False
        self.code_hash = parity.safe_code_hash()  # once: hashing the package per heartbeat would be wasteful
        self.tools = tool_offer.ToolScan()  # AI tools of this machine, for the dashboard's forms
        self.strict = False  # tests (Supervisor.solo): re-raise coordinator errors after notifying; koi up never does
        self._state_lock = threading.Lock()  # state.json: the heartbeat thread and write_state must not interleave

    @classmethod
    def solo(cls, engine: Engine) -> "Supervisor":
        """A one-project supervisor around an existing engine: the one-project case of `koi up`, used by
        `Engine.tick` / `Engine.schedule` (tests and helpers). Never reads ~/.koi; errors are re-raised."""
        sup = cls(gcfg=config_mod.GlobalConfig(), smoke_fn=lambda *a, **k: None)
        sup.engines = {engine.cfg.name: engine}
        if engine.cfg.billing.mode == "subscription" and budget_mod.uses_claude(engine.cfg):
            sup.sub_budget = engine.budget
        sup.strict = True
        return sup

    # ---------------------------------------------------------------- projects
    def refresh_projects(self) -> None:
        gone.drop(self)
        for name in config_mod.projects():
            if self.only and name not in self.only:
                continue
            if name in self.engines:
                continue
            try:
                cfg = config_mod.load(name)
            except Exception as e:  # a broken koi.yaml must not stop the other projects
                if name not in self._known_projects:
                    print(f"[koi] {name}: config error: {e}", file=sys.stderr)
                self._known_projects.add(name)
                continue
            self._known_projects.add(name)
            if not cfg.enabled or gone.why(name, cfg.repo):
                continue
            self.engines[name] = self.engine_factory(cfg, shared_budget.join(self, cfg))
            self.engines[name].clear_stale_workspaces()
            self.engines[name].notify(f"{name}: joined ({cfg.billing.mode}, {cfg.runner.kind} runner)", push=False)

    # ------------------------------------------------------------------- loop
    def run_forever(self) -> int:
        signal.signal(signal.SIGTERM, lambda *_: self.stop_event.set())
        signal.signal(signal.SIGINT, lambda *_: self.stop_event.set())
        pid_path().parent.mkdir(parents=True, exist_ok=True)
        pid_path().write_text(str(os.getpid()))
        hb_stop = threading.Event()
        hb = threading.Thread(target=self._heartbeat, args=(hb_stop,), name="koi-heartbeat", daemon=True)
        hb.start()
        try:
            while not self.stop_event.is_set():
                try:
                    self.tick()
                except Exception:
                    print(f"[koi] supervisor error: {traceback.format_exc(limit=4)}", file=sys.stderr, flush=True)
                if self.restart_requested:
                    for e in self.engines.values():
                        self._guard(e, e.stop_background)
                    return RESTART_EXIT  # agent runs keep going; the new process adopts them
                self.stop_event.wait(self.gcfg.tick_seconds)
            for e in self.engines.values():
                e.shutdown()
            return 0
        finally:
            hb_stop.set()
            hb.join(timeout=5)
            if not self.restart_requested:
                pid_path().unlink(missing_ok=True)
                self.write_state(running=False)

    def _heartbeat(self, stop: threading.Event) -> None:
        while not stop.wait(self.heartbeat_seconds):
            self.touch_state()

    def touch_state(self) -> None:
        """Heartbeat: patch only `updated` and `activity` in the existing state.json, so the dashboard sees koi alive
        during a long blocking step. Touches no engine or SQLite (runs on a second thread); never revives a stopped state."""
        try:
            path = state_path()
            with self._state_lock:  # read-modify-replace must not straddle a write_state
                data = json.loads(path.read_text())
                sup = data["supervisor"]
                if not sup.get("running") or sup.get("pid") != os.getpid():
                    return
                sup["updated"] = dt.datetime.now(dt.timezone.utc).isoformat()
                sup["activity"] = self.current_activity()
                tmp = path.with_suffix(".hb.tmp")
                tmp.write_text(json.dumps(data, indent=1))
                tmp.replace(path)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass

    def current_activity(self) -> str | None:
        for e in list(self.engines.values()):
            if getattr(e, "busy", None):
                return e.busy
        return self.activity

    def tick(self) -> None:
        self.tools.refresh()
        self.process_requests()  # first, so a project created from the dashboard joins this tick
        self.refresh_projects()
        self.tick_engines()
        for e in self.engines.values():
            self._guard(e, lambda e=e: self.write_history(e))
        if self.sub_budget:
            self.sub_budget.usage()  # cached for 60 s; `/usage` costs no tokens. Keeps the dashboard current.
        self.write_state()
        if any(e.self_updated for e in self.engines.values()) and not self._restart_waits():
            self.maybe_restart()

    def tick_engines(self) -> None:
        """The per-project part of a tick: Engine.tick_steps "before", schedule across projects, "after"."""
        for e in self.engines.values():
            for step, what in e.tick_steps("before"):
                self._guard(e, step, what)
        self.last_gate_info = None  # set again by schedule() only while a gate applies (no stale pause)
        self.schedule()
        for e in self.engines.values():
            for step, what in e.tick_steps("after"):
                self._guard(e, step, what)
            self._guard(e, e.save_queue_snapshot, None)  # last: it describes the tick as it ended (T-329)

    def _guard(self, e: Engine, fn, activity: str | None = None) -> None:
        name = getattr(getattr(e, "cfg", None), "name", None)
        self.activity = (f"{activity} ({name})" if name else activity) if activity else None
        try:
            fn()
        except Exception:
            text = f"{e.cfg.name}: coordinator error: {traceback.format_exc(limit=3)}"
            try:
                e.notify(text, kind="error")
            except Exception:  # e.g. its database is gone: one project must never stop the others or the restart
                print(f"[koi] {text}", file=sys.stderr, flush=True)
            if self.strict:
                raise
        finally:
            self.activity = None

    # ------------------------------------------------------------- scheduling
    def schedule(self) -> None:
        self._cands: list[tuple[Engine, object]] = []
        self._reserved: dict[str, list[str]] = {}
        self._gates: dict[str, tuple] = {}  # project -> (gate, its max_parallel, shared by projects), for unstarted.py
        try:
            self._schedule()
            self._gate_while_busy()
        finally:
            try:
                unstarted.explain(self)  # after the starts: which limit held the others
            except Exception:
                pass

    def _gate_while_busy(self) -> None:
        """With every slot busy nothing asks the gate, but it still says whether the next agent may start."""
        subs = [e for e in self.engines.values() if self.sub_budget is not None and e.budget is self.sub_budget]
        if self.last_gate_info is None and reserve.claude_runs(subs):
            self.last_gate_info = self._gate_info(self.sub_budget.gate(), subs[0].cfg.billing.max_parallel, self.running_total())

    def _schedule(self) -> None:
        pause_check.recheck(self)
        reserve.protect(self)
        shared_budget.refresh(self)  # the settings may have changed: who waits on the Claude budget now
        pending: list[tuple[bool, int, int, int, Engine, object, str]] = []
        reserved: dict[str, list[str]] = {}

        def global_free() -> float:
            total = self.gcfg.max_agents_total
            if total is None:
                return float("inf")
            return total - sum(len(x.store.active_runs()) for x in self.engines.values()) \
                - sum(len(v) for v in reserved.values())

        for e in self.engines.values():  # finish before starting, in every project, before any other start
            e.global_free = global_free
            # one subscription budget limits every project, so its gate counts agents across all of them
            e.running_total = self.running_total if self.sub_budget is not None and getattr(e, "budget", None) is self.sub_budget else None
            try:
                reserved[e.cfg.name] = e.prepare_schedule()
            except Exception:
                reserved[e.cfg.name] = []
                e.notify(f"{e.cfg.name}: scheduling error: {traceback.format_exc(limit=3)}", kind="error")
                if self.strict:
                    raise
        for order, e in enumerate(self.engines.values()):
            try:
                cands = e.candidates()
            except Exception:
                e.notify(f"{e.cfg.name}: scheduling error: {traceback.format_exc(limit=3)}", kind="error")
                if self.strict:
                    raise
                continue
            self._cands.extend((e, t) for t, _ in cands)
            for k, (t, role) in enumerate(cands):
                pending.append((t.kind != "bug", t.priority, k, order, e, t, role))  # fair: interleave projects at equal priority
        if not pending:
            return
        self._reserved = reserved
        pending.sort(key=lambda p: p[:4])  # bugs first, then priority (as Engine.candidates)

        active = {name: len(e.store.active_runs()) for name, e in self.engines.items()}
        total = self.gcfg.max_agents_total
        free = float("inf") if total is None else total - sum(active.values())
        free -= sum(len(v) for v in reserved.values())  # a reserved slot goes to no other start
        for name, v in reserved.items():
            active[name] += len(v)
        if free <= 0:
            return

        for p in [p for p in pending if p[4].is_command_role(p[6])]:  # shell commands: no budget gate
            pending.remove(p)
            if free > 0 and active[p[4].cfg.name] < p[4].cfg.billing.max_parallel and p[4].try_start(p[5], p[6]):
                free -= 1
                active[p[4].cfg.name] += 1
        if not pending:
            return
        for p in [p for p in pending if p[4].is_unmetered_by_claude(p[5], p[6])]:  # codex etc.: own caps, no /usage gate
            pending.remove(p)
            if free > 0 and active[p[4].cfg.name] < p[4].cfg.billing.max_parallel and p[4].try_start_unmetered(p[5], p[6]):
                free -= 1
                active[p[4].cfg.name] += 1
        if not pending:
            return

        def fallbacks(engines: list[Engine]) -> None:
            """Claude is waiting for these engines: start what may run on the fallback tool (T-177)."""
            nonlocal free, pending
            for e in engines:
                if e in handled:
                    continue
                handled.add(e)
                mine = [(p[5], p[6]) for p in pending if p[4] is e]
                room = min(e.cfg.billing.max_parallel - active[e.cfg.name], free)
                n = e.start_fallbacks(mine, int(room)) if mine and room > 0 else 0
                free -= n
                active[e.cfg.name] += n
                busy = {r["ticket_id"] for r in e.store.active_runs()}
                pending = [p for p in pending if p[4] is not e or p[5].id not in busy]

        handled: set = set()
        sub_free = None
        sub_engines = [e for e in self.engines.values() if e.budget is self.sub_budget and self.sub_budget]
        if self.sub_budget and any(p[4] in sub_engines for p in pending):
            gate = self.sub_budget.gate()
            shared_max = self._shared_max()
            for e in sub_engines:
                self._gates[e.cfg.name] = (gate, shared_max or e.cfg.billing.max_parallel, True)
            self.last_gate_info = self._gate_info(gate, sub_engines[0].cfg.billing.max_parallel, self.running_total())
            if gate.allowed == 0:
                fallbacks(sub_engines)
                if not any(e.usage_paused() for e in sub_engines):  # already paused: don't notify every tick
                    self._pause_subscription(sub_engines, gate)
                pending = [p for p in pending if p[4] not in sub_engines]
            else:
                sub_engines[0].note_gate(gate)  # every tick: the usage-read warning counts reads
                self.last_gate = gate.reason
                sub_free = gate.allowed - sum(active[e.cfg.name] for e in sub_engines)

        api_free = {}
        api_info = None
        api_limited = False
        for e in self.engines.values():
            if e not in sub_engines:
                g = e.budget.gate()
                self._gates[e.cfg.name] = (g, e.cfg.billing.max_parallel, False)
                if api_info is None or (not api_limited and g.allowed < e.cfg.billing.max_parallel):
                    api_info = self._gate_info(g, e.cfg.billing.max_parallel, len(e.store.active_runs()))  # first limiting gate wins
                    api_limited = g.allowed < e.cfg.billing.max_parallel
                if g.allowed == 0:
                    paused = e.usage_paused()
                    fallbacks([e])
                    if not paused:
                        e._pause_for(g.reason, g.resume_at, g)
                api_free[e.cfg.name] = min(e.cfg.billing.max_parallel, g.allowed) - active[e.cfg.name]

        sub_info = self.last_gate_info
        sub_limited = sub_info is not None and sub_info["allowed"] < sub_info["max"]
        if api_info is not None and (sub_info is None or (api_limited and not sub_limited)):
            self.last_gate_info = api_info  # report the gate that actually limits koi
        fallbacks([e for e in self.engines.values() if e.usage_paused()])
        # a paused engine's candidates are fallback-only: never start them on the primary tool
        pending = [p for p in pending if p[4].is_command_role(p[6]) or not p[4].usage_paused()]

        for _, _, _, _, e, t, role in pending:
            if free <= 0:
                break
            name = e.cfg.name
            if e in sub_engines:
                if sub_free is None or sub_free <= 0 or active[name] >= e.cfg.billing.max_parallel:
                    continue
            elif api_free.get(name, 0) <= 0:
                continue
            if e.try_start(t, role):
                free -= 1
                active[name] += 1
                if e in sub_engines:
                    sub_free -= 1
                else:
                    api_free[name] -= 1

    def _pause_subscription(self, engines: list[Engine], gate) -> None:
        resume = gate.resume_at or dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=30)
        for i, e in enumerate(engines):
            if i == 0:
                e._pause_for(gate.reason, resume, gate, pause_mod.claude_pause_tool(e.cfg))  # one notification for the account
            else:
                e.store.set("paused_until", resume.astimezone(dt.timezone.utc).isoformat())
                e.store.set("pause_info", json.dumps(pause_mod.info_of_gate(gate, resume, pause_mod.claude_pause_tool(e.cfg))))

    # --------------------------------------------------------------- requests
    def process_requests(self) -> None:
        d = requests_dir()
        if not d.exists():
            return
        done = d / "done"
        for path in sorted(d.glob("*.json")):
            try:
                req = json.loads(path.read_text())
                reply = self.handle_request(req)
                result = {"ok": True, **(reply if isinstance(reply, dict) else {"message": reply})}
            except Exception as e:
                result = {"ok": False, "message": str(e)}
            done.mkdir(exist_ok=True)
            (done / path.name).write_text(json.dumps({**result, "request": path.name}))
            path.unlink(missing_ok=True)
            print(f"[koi] request {path.name}: {result['message']}", file=sys.stderr, flush=True)

    def handle_request(self, req: dict) -> str | dict:
        """The sentence for the page, or a dict with it as `message` and more for the page."""
        kind = req.get("type")
        if kind == "new_project":
            chosen = self.tools.for_request(req)
            pdir = projects_mod.new_project(req["name"], req.get("idea"), auto_merge=req.get("auto_merge", True),
                                           kind=req.get("ticket_kind") or "feature", **chosen)
            text = tool_offer.done_text("created", pdir.name, chosen["tool"])
            if not (req.get("setup") and req.get("idea")):
                return text
            why = kai_requests.start_setup(pdir.name, chosen["tool"], req["idea"])
            return {"message": text, "project": pdir.name, "no_kai": why}
        if kind == "add_project":
            extra = {k: req[k] for k in ("verify", "base_branch", "work_branch", "runner") if req.get(k)}
            chosen = self.tools.for_request(req)
            pdir = projects_mod.init_project(Path(req["repo"]), req.get("name"),
                                             auto_merge=bool(req.get("auto_merge", False)), **extra, **chosen)
            return tool_offer.done_text("added", pdir.name, chosen["tool"])
        if kind == "stop_runs":
            names = [req["project"]] if req.get("project") else list(self.engines)
            n = sum(self.engines[name].stop_runs(pause=True) for name in names if name in self.engines)
            return f"stopped {n} run(s); paused {', '.join(names)}"
        if kind == "release":
            name = req.get("project")
            if name not in self.engines:
                raise ValueError(f"no such project: {name}")
            from koi.gitops import GitError
            from koi.release import ReleaseError

            try:
                return f"{name}: released v{self.engines[name].release(req.get('version') or None, by='dashboard')}"
            except (ReleaseError, GitError) as e:
                raise ValueError(f"{name}: release failed: {e}") from None
        if kind == "self_update":  # a release made by `koi release` (another process): restart on it
            name = req.get("project")
            if name not in self.engines:
                raise ValueError(f"no such project: {name}")
            e, tag = self.engines[name], str(req.get("tag") or "")
            if not e.cfg.git.self_update:
                return f"{name}: git.self_update is off; not restarting"
            if not tag or not e.self_update_ready(tag):
                return f"{name}: checkout is not on the release branch at {tag or 'the tag'}; not restarting"
            e.self_updated = True
            return f"{name}: will restart on {tag}"
        if kind == kai_requests.KIND:
            return kai_requests.start()
        raise ValueError(f"unknown request type {kind!r}")

    # ------------------------------------------------------------------ state
    def write_history(self, e: Engine) -> bool:
        """Snapshot the repo for the dashboard when its refs changed (at most every HISTORY_MIN_SECONDS)."""
        name, repo = e.cfg.name, Path(e.cfg.repo)
        last = self._hist.get(name)
        now = time.monotonic()
        if last and now - last[1] < HISTORY_MIN_SECONDS:
            return False
        fp = gitops.refs_fingerprint(repo)
        if last and last[0] == fp and paths.history_json(name).exists():
            return False
        g = e.cfg.git
        data = gitops.snapshot(repo, g.work_branch, g.release_branch, limit=100, details=30)
        data["updated"] = dt.datetime.now(dt.timezone.utc).isoformat()
        path = paths.history_json(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data))
        tmp.replace(path)
        self._hist[name] = (fp, now)
        return True

    def _gate_info(self, gate, max_parallel: int, running: int = 0) -> dict:
        """Structured gate for state.json: why koi runs fewer agents than allowed."""
        kind = gate.kind or ("full" if gate.allowed >= max_parallel else "")
        cap = min(max_parallel, self.gcfg.max_agents_total or max_parallel)
        message = gate.message or gate.reason
        if kind == "full" and cap < max_parallel:  # max_agents_total is the real ceiling
            message = message.replace(f"all {max_parallel} agents", f"all {cap} agents (max_agents_total)", 1)
        elif cap < max_parallel:  # slow_band / pace messages: show the real ceiling
            message = message.replace(f"of {max_parallel} agents", f"of {cap} agents", 1)
        return {"kind": kind, "allowed": min(gate.allowed, cap), "max": cap,
                # unclamped by max_agents_total: ops.speed_info scales the gate's scope to whole-koi numbers with them
                "scope_max": max_parallel, "scope_allowed": min(gate.allowed, max_parallel),
                "message": message, "reason": gate.reason, "resume_at": gate.resume_at.isoformat() if gate.resume_at else None,
                "setting": getattr(gate, "setting", None), "numbers": getattr(gate, "numbers", ""),
                "running": running, "cause": getattr(gate, "cause", "") or budget_mod.CAUSE_OF_KIND.get(kind, ""),
                "windows": list(getattr(gate, "windows", []) or []), "also": getattr(gate, "also", ""),
                "window": getattr(gate, "window", ""), "line": getattr(gate, "line", None)}

    def _safe_speed(self) -> dict | None:
        try:
            return self.speed_facts()
        except Exception:  # the state file must always be written
            return None

    def speed_facts(self) -> dict:
        """What `ops.speed_sentence` needs besides the gate (T-299): agents running, the ceiling, pause, file cap."""
        engines = list(self.engines.values())
        return {"running": sum(len(e.store.active_runs()) for e in engines), "max": self.ceiling(),
                "uncapped": self.ceiling(clamp=False),
                "paused": bool(engines) and all(e.store.get("paused") == "1" for e in engines),
                "pause": pause_mod.earliest([pause_mod.pause_state(e.store) for e in engines]),
                "ready": self.ready_count(), "windows": self._usage_windows(),
                "held": [h for e in engines if getattr(e, "reasons", None) is not None
                         for h in limit_reasons.held(e.reasons.all(), e.cfg.name if len(engines) > 1 else "")],
                "same_file": sum(int(getattr(e, "file_capped", 0) or 0) for e in engines)}

    def _usage_windows(self) -> list[dict]:
        """The shared budget's windows, also while no gate was asked because every agent slot is busy. Never reads `/usage`."""
        u = getattr(self.sub_budget, "_cache", None)
        return self.sub_budget.windows_info(u) if u is not None else []

    def ready_count(self) -> int:
        """Tickets that could start (this tick's candidates) but have no run: "No ready work" only when this is 0."""
        return sum(1 for e, t in getattr(self, "_cands", [])
                   if t.id not in e.started_tick and all(r["ticket_id"] != t.id for r in e.store.active_runs()))

    def _shared_max(self) -> int | None:
        """`max_parallel` of the shared subscription budget; None when that budget has no config of its own."""
        billing = getattr(getattr(self.sub_budget, "cfg", None), "billing", None)
        cap = getattr(billing, "max_parallel", None)
        return cap if isinstance(cap, int) and cap > 0 else None

    def ceiling(self, clamp: bool = True) -> int:
        """Most agents koi may run at once across every project (T-299): each project's max_parallel, summed;
        the shared subscription budget caps its projects together at its own max_parallel; max_agents_total caps all
        (skipped with clamp=False)."""
        sub = [e for e in self.engines.values() if self.sub_budget is not None and e.budget is self.sub_budget]
        own = sum(e.cfg.billing.max_parallel for e in self.engines.values() if e not in sub)
        if sub:
            total_sub = sum(e.cfg.billing.max_parallel for e in sub)
            own += min(total_sub, self._shared_max() or total_sub)
        if clamp and self.gcfg.max_agents_total:
            own = min(own, self.gcfg.max_agents_total)
        return own

    def running_total(self) -> int:
        """Agents running across the projects on the shared subscription budget (API projects have their own gates)."""
        return sum(len(e.store.active_runs()) for e in self.engines.values()
                   if self.sub_budget is not None and e.budget is self.sub_budget)

    def write_state(self, running: bool = True) -> None:
        usage = self.sub_budget._cache if self.sub_budget else None
        data = {
            "version": __version__,
            "code_hash": self.code_hash,
            "supervisor": {"running": running, "pid": os.getpid(), "started": self.started.isoformat(),
                           "updated": dt.datetime.now(dt.timezone.utc).isoformat(), "activity": self.current_activity(),
                           "max_agents_total": self.gcfg.max_agents_total,
                           "max_parallel": self.gcfg.max_agents_total},
            "gate": self.last_gate,
            "gate_info": self.last_gate_info,
            "speed": self._safe_speed(),
            "usage": None if not usage else {
                "summary": usage.summary(raw=True),
                "windows": [{"name": "session" if i == 0 and usage.session else "week", "pct": w.pct,
                             "resets": w.resets.isoformat() if w.resets else None}
                            for i, w in enumerate(usage.windows)],
                "reserve_for_me": self.sub_budget.cfg.billing.reserve_for_me,
            },
            "projects": {name: {**dict(zip(("state", "detail"), e.project_state())),
                                **({"background": bg} if (bg := getattr(e, "background_state", list)()) else {})}
                         for name, e in self.engines.items()},
            **self.tools.state(),
        }
        path = state_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        with self._state_lock:
            tmp.write_text(json.dumps(data, indent=1))
            tmp.replace(path)

    # --------------------------------------------------------------- restart
    def smoke_check(self) -> tuple[bool, str]:
        """Does the new code still load every project this supervisor runs? Returns (ok, reason)."""
        try:
            proc = self.smoke_fn()
        except subprocess.TimeoutExpired:
            return False, f"`koi smoke` did not finish within {SMOKE_TIMEOUT} s"
        except OSError as e:
            return False, f"`koi smoke` could not start: {e}"
        secrets = tuple(v for e in self.engines.values()
                        for v in (getattr(getattr(e, "cfg", None), "secrets", None) or {}).values())
        tail = _redact((proc.stderr or "")[-800:], secrets).strip()
        if proc.returncode != 0:
            return False, f"`koi smoke` exited with {proc.returncode}:\n{tail}"
        try:
            found = json.loads(proc.stdout)["projects"]
            if not isinstance(found, dict):
                raise TypeError("projects is not an object")
        except (ValueError, KeyError, TypeError) as e:
            return False, f"`koi smoke` printed something unexpected ({e}):\n{tail}"
        problems = []
        for name in sorted(self.engines):
            if name not in found:
                problems.append(f"{name}: not found")
            elif found[name] != "ok":
                problems.append(f"{name}: {_redact(str(found[name]), secrets)}")
        if problems:
            return False, "projects that would stop loading:\n" + "\n".join(problems)
        return True, ""

    def _checkout_head(self, engines: list[Engine]) -> str | None:
        """HEAD of the checkout koi updated (to retry the smoke test only after a new update)."""
        for e in engines:
            repo = getattr(getattr(e, "cfg", None), "repo", None)
            if repo is None:
                continue
            r = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True)
            if r.returncode == 0:
                return r.stdout.strip()
        return None

    def _restart_waits(self) -> bool:
        """A restart stops the merge tests that are running, and they start over. Wait for them, but at most
        RESTART_WAIT_MIN; no new merge starts meanwhile."""
        now = time.monotonic()
        self._restart_since = self._restart_since or now
        waits = any(getattr(e, "merges_under_test", bool)() for e in self.engines.values()) and now - self._restart_since < RESTART_WAIT_MIN * 60
        for e in self.engines.values():
            e.restart_pending = waits
        if not waits:
            self._restart_since = None
        return waits

    def maybe_restart(self) -> None:
        """koi merged a change to its own code: update the install (if install.sh made it), restart if the new
        code imports and still loads every running project (read-only smoke test)."""
        updated = [e for e in self.engines.values() if e.self_updated]
        for e in self.engines.values():
            e.self_updated = False
        any_engine = next(iter(self.engines.values()))
        head = self._checkout_head(updated)
        if head is not None and head == self._smoke_failed_head:
            return  # this update already failed the smoke test and the human was told; wait for a new one
        if lifecycle.read_install() is not None:
            # Installed by install.sh: the running code is the tool install, not the checkout; update it.
            out: list[str] = []
            if self.update_fn(version=None, restart=False, say=out.append) != 0:
                any_engine.notify("koi merged an update to itself but `koi update` failed; staying on the "
                                  "running version:\n" + "\n".join(out)[-800:], kind="error")
                return
        check = subprocess.run([sys.executable, "-c", "import koi.cli, koi.engine, koi.supervisor, koi.web.server"],
                               capture_output=True, text=True)
        if check.returncode != 0:
            any_engine.notify(f"koi merged an update but the new code does not import; staying on the running "
                              f"version until a fix is merged:\n{check.stderr[-800:]}", kind="error")
            return
        ok, reason = self.smoke_check()
        if not ok:
            self._smoke_failed_head = head
            any_engine.notify("koi merged an update to itself, but the new code failed the smoke test against "
                              "~/.koi, so koi keeps running the old version (no restart). Fix it with a new merge, "
                              f"or restart koi by hand once the data is ready.\n{reason[-1200:]}", kind="error")
            return
        self._smoke_failed_head = None
        any_engine.notify("koi updated itself and is restarting.", kind="self_update")
        for e in self.engines.values():
            getattr(e, "schedule_health_scan", lambda: None)()  # recheck runtime parity once koi up has restarted the dashboard
        self.restart_requested = True
