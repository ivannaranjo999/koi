"""The supervisor: one `koi up` process that runs every project on this machine.

- Optional total agent cap across projects (`max_agents_total` in ~/.koi/config/koi.yaml; unset = none);
  each project's own `billing.max_parallel` still applies.
- One shared SubscriptionBudget: Claude usage limits are per account, not per project. Projects that never run claude
  are not on it (`shared_budget.py`).
- Picks up new or re-enabled projects while running, and leaves out a switched-off one once its agents ended.
- Handles requests from the dashboard (~/.koi/state/requests/*.json) that need the host: new projects, stopping and
  restarting runs.
- Writes ~/.koi/state/state.json every tick for the dashboard.
- After koi merges a change to its own code (git.self_update), runs `koi update` when install.sh installed koi,
  checks the new code imports, runs it read-only against the real ~/.koi (`koi smoke`: every project loaded
  now must still load) and only then restarts itself. Otherwise it notifies (once per checkout HEAD) and keeps
  running the old code.

This module is the hub: the loop, the projects and the requests. Scheduling, state.json and the restart are mixins in
`supervisor_parts/`.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import signal
import sys
import threading
import traceback

from koi import budget as budget_mod, config as config_mod, lifecycle, projects as projects_mod
from koi import fixed_values, gone, machine_billing, parity, project_off, run_control, run_load, shared_budget
from koi import tool_offer
from koi.engine import Engine
from koi.kai import requests as kai_requests
from koi.supervisor_parts.restart import RestartMixin, _run_smoke
from koi.supervisor_parts.fairness import FairnessMixin, StartOrder
from koi.supervisor_parts.scheduling import SchedulingMixin
from koi.supervisor_parts.state_file import StateMixin, pid_path, requests_dir, state_path

RESTART_EXIT = 75
# A request file of an older dashboard may still wait: it is answered with the command and changes nothing.
GONE_REQUESTS = {"release": "koi create release", "add_project": "koi create project --repo PATH"}
HEARTBEAT_SECONDS = 15  # state.json is refreshed this often while a long step blocks the loop


class Supervisor(SchedulingMixin, StateMixin, RestartMixin, FairnessMixin):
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
        self.billing_stamp = machine_billing.stamp()  # koi.yaml as last followed, before any project is loaded
        self.stop_event = threading.Event()
        self.activity: str | None = None  # what the loop is doing now (shown by the dashboard while a step blocks)
        self.heartbeat_seconds = HEARTBEAT_SECONDS
        self.started = dt.datetime.now(dt.timezone.utc)
        self.last_gate = None
        self.last_gate_info: dict | None = None  # structured gate for state.json (`gate_info`)
        self.start_order = StartOrder()  # which project started last: the fair share of free slots
        self._known_projects: set[str] = set()
        self.restart_requested = False
        self.code_hash = parity.safe_code_hash()  # once: hashing the package per heartbeat would be wasteful
        self.tools = tool_offer.ToolScan()  # AI tools of this machine, for the dashboard's forms
        self.load = run_load.LoadScan()  # CPU and memory of the agent containers, for the dashboard's run view
        self.strict = False  # tests (Supervisor.solo): re-raise coordinator errors after notifying; koi up never does
        self._state_lock = threading.Lock()  # state.json: the heartbeat thread and write_state must not interleave

    @classmethod
    def solo(cls, engine: Engine) -> "Supervisor":
        """A one-project supervisor around an existing engine: the one-project case of `koi up`, used by
        `Engine.tick` / `Engine.schedule` (tests and helpers). Never reads ~/.koi; errors are re-raised."""
        sup = cls(gcfg=config_mod.GlobalConfig(), smoke_fn=lambda *a, **k: None)
        sup.engines = {engine.cfg.name: engine}
        sup._follow_reloads(engine)
        if engine.cfg.billing.mode == "subscription" and budget_mod.uses_claude(engine.cfg):
            sup.sub_budget = engine.budget
        sup.strict = True
        return sup

    # ---------------------------------------------------------------- projects
    def _follow_reloads(self, engine: Engine) -> None:
        engine.on_reload = lambda: shared_budget.refresh(self)  # before anything of the tick asks the budget

    def refresh_projects(self) -> None:
        gone.drop(self)
        project_off.drop(self)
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
            self._follow_reloads(self.engines[name])
            self.engines[name].clear_stale_workspaces()
            self.engines[name].notify(f"{name}: joined ({cfg.billing.mode}, {cfg.runner.kind} runner)")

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
                self.stop_event.wait(fixed_values.TICK_SECONDS)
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
        if self.sub_budget:
            # cached for 60 s; `/usage` costs no tokens. Keeps the dashboard current. Read before scheduling, so that
            # a pause's sentence and the usage table in state.json come from the same reading
            self.sub_budget.usage()
        self.tick_engines()
        self.load.refresh(self.container_runs())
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
            self._guard(e, e.save_queue_snapshot, None)  # last: it describes the tick as it ended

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
        if kind == "stop_runs":
            names = [req["project"]] if req.get("project") else list(self.engines)
            n = sum(self.engines[name].stop_runs(pause=True) for name in names if name in self.engines)
            return f"stopped {n} run(s); paused {', '.join(names)}"
        if kind == "restart_run":
            name = req.get("project")
            if name not in self.engines:
                raise ValueError(f"no such project: {name}")
            return run_control.restart(self.engines[name], int(req["run"]))
        if kind == "self_update":  # a release made by `koi create release` (another process): restart on it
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
        if kind in GONE_REQUESTS:
            raise ValueError(f"the dashboard no longer does this; run `{GONE_REQUESTS[kind]}`")
        raise ValueError(f"unknown request type {kind!r}")
