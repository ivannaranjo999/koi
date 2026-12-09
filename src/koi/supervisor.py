"""The supervisor: one `koi up` process that runs every project on this machine.

- One shared agent limit (`max_parallel` in ~/.koi/config/koi.yaml) across projects.
- One shared SubscriptionBudget: Claude usage limits are per account, not per project.
- Picks up new or re-enabled projects while running.
- Handles requests from the dashboard (~/.koi/state/requests/*.json) that need the host: new projects, stopping runs.
- Writes ~/.koi/state/state.json every tick for the dashboard.
- After koi merges a change to its own code (git.self_update), runs `koi update` when install.sh installed koi,
  checks the new code imports and restarts itself.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import signal
import subprocess
import sys
import threading
import traceback
from pathlib import Path

from koi import __version__, budget as budget_mod, config as config_mod, lifecycle, paths, projects as projects_mod
from koi.engine import Engine
from koi.store import Store

RESTART_EXIT = 75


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


class Supervisor:
    def __init__(self, only: list[str] | None = None, gcfg: config_mod.GlobalConfig | None = None,
                 engine_factory=None, usage_fetch=None, update_fn=None):
        self.gcfg = gcfg or config_mod.load_global()
        self.only = only
        self.engines: dict[str, Engine] = {}
        self.engine_factory = engine_factory or (lambda cfg, budget: Engine(cfg, budget=budget))
        self.usage_fetch = usage_fetch
        self.update_fn = update_fn or lifecycle.update  # self-update of an install.sh install
        self.sub_budget: budget_mod.SubscriptionBudget | None = None
        self.stop_event = threading.Event()
        self.started = dt.datetime.now(dt.timezone.utc)
        self.last_gate = None
        self._known_projects: set[str] = set()
        self.restart_requested = False

    # ---------------------------------------------------------------- projects
    def refresh_projects(self) -> None:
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
            if not cfg.enabled:
                continue
            budget = None
            if cfg.billing.mode == "subscription":
                if self.sub_budget is None:
                    store = Store(paths.global_db())
                    kwargs = {"fetch": self.usage_fetch} if self.usage_fetch else {}
                    self.sub_budget = budget_mod.SubscriptionBudget(cfg, store, **kwargs)
                budget = self.sub_budget
            self.engines[name] = self.engine_factory(cfg, budget)
            self.engines[name].notify(f"{name}: joined ({cfg.billing.mode}, {cfg.runner.kind} runner)", push=False)

    # ------------------------------------------------------------------- loop
    def run_forever(self) -> int:
        signal.signal(signal.SIGTERM, lambda *_: self.stop_event.set())
        signal.signal(signal.SIGINT, lambda *_: self.stop_event.set())
        pid_path().parent.mkdir(parents=True, exist_ok=True)
        pid_path().write_text(str(os.getpid()))
        try:
            while not self.stop_event.is_set():
                try:
                    self.tick()
                except Exception:
                    print(f"[koi] supervisor error: {traceback.format_exc(limit=4)}", file=sys.stderr, flush=True)
                if self.restart_requested:
                    return RESTART_EXIT  # runs keep going; the new process adopts them
                self.stop_event.wait(self.gcfg.tick_seconds)
            for e in self.engines.values():
                e.shutdown()
            return 0
        finally:
            if not self.restart_requested:
                pid_path().unlink(missing_ok=True)
                self.write_state(running=False)

    def tick(self) -> None:
        self.process_requests()  # first, so a project created from the dashboard joins this tick
        self.refresh_projects()
        for e in self.engines.values():
            self._guard(e, e.ensure_work_branch)
            self._guard(e, e.check_runs)
            self._guard(e, e.sync_remote)
        self.schedule()
        for e in self.engines.values():
            self._guard(e, e.auto_release)
            self._guard(e, e.update_state)
        if self.sub_budget:
            self.sub_budget.usage()  # cached for 60 s; `/usage` costs no tokens. Keeps the dashboard current.
        self.write_state()
        if any(e.self_updated for e in self.engines.values()):
            self.maybe_restart()

    @staticmethod
    def _guard(e: Engine, fn) -> None:
        try:
            fn()
        except Exception:
            e.notify(f"{e.cfg.name}: coordinator error: {traceback.format_exc(limit=3)}", kind="error")

    # ------------------------------------------------------------- scheduling
    def schedule(self) -> None:
        pending: list[tuple[int, int, int, Engine, object, str]] = []
        for order, e in enumerate(self.engines.values()):
            try:
                cands = e.candidates()
            except Exception:
                e.notify(f"{e.cfg.name}: scheduling error: {traceback.format_exc(limit=3)}", kind="error")
                continue
            for k, (t, role) in enumerate(cands):
                pending.append((t.priority, k, order, e, t, role))  # fair: interleave projects at equal priority
        if not pending:
            return
        pending.sort(key=lambda p: p[:3])

        active = {name: len(e.store.active_runs()) for name, e in self.engines.items()}
        free = self.gcfg.max_parallel - sum(active.values())
        if free <= 0:
            return

        sub_free = None
        sub_engines = [e for e in self.engines.values() if e.budget is self.sub_budget and self.sub_budget]
        if self.sub_budget and any(p[3] in sub_engines for p in pending):
            gate = self.sub_budget.gate()
            if gate.allowed == 0:
                self._pause_subscription(sub_engines, gate)
                pending = [p for p in pending if p[3] not in sub_engines]
            else:
                if gate.reason != self.last_gate:
                    sub_engines[0].note_gate(gate)
                    self.last_gate = gate.reason
                sub_free = gate.allowed - sum(active[e.cfg.name] for e in sub_engines)

        api_free = {}
        for e in self.engines.values():
            if e not in sub_engines:
                g = e.budget.gate()
                if g.allowed == 0:
                    e._pause_for(g.reason, g.resume_at)
                api_free[e.cfg.name] = min(e.cfg.billing.max_parallel, g.allowed) - active[e.cfg.name]

        for _, _, _, e, t, role in pending:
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
                e._pause_for(gate.reason, resume)  # one notification for the account
            else:
                e.store.set("paused_until", resume.astimezone(dt.timezone.utc).isoformat())

    # --------------------------------------------------------------- requests
    def process_requests(self) -> None:
        d = requests_dir()
        if not d.exists():
            return
        done = d / "done"
        for path in sorted(d.glob("*.json")):
            try:
                req = json.loads(path.read_text())
                message = self.handle_request(req)
                result = {"ok": True, "message": message}
            except Exception as e:
                result = {"ok": False, "message": str(e)}
            done.mkdir(exist_ok=True)
            (done / path.name).write_text(json.dumps({**result, "request": path.name}))
            path.unlink(missing_ok=True)
            print(f"[koi] request {path.name}: {result['message']}", file=sys.stderr, flush=True)

    def handle_request(self, req: dict) -> str:
        kind = req.get("type")
        if kind == "new_project":
            pdir = projects_mod.new_project(req["name"], req.get("idea"), auto_merge=req.get("auto_merge", True))
            return f"created project {pdir.name}"
        if kind == "add_project":
            pdir = projects_mod.init_project(Path(req["repo"]), req.get("name"),
                                             auto_merge=bool(req.get("auto_merge", False)))
            return f"added project {pdir.name}"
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
                return f"{name}: released v{self.engines[name].release(req.get('version') or None)}"
            except (ReleaseError, GitError) as e:
                raise ValueError(f"{name}: release failed: {e}") from None
        raise ValueError(f"unknown request type {kind!r}")

    # ------------------------------------------------------------------ state
    def write_state(self, running: bool = True) -> None:
        usage = self.sub_budget._cache if self.sub_budget else None
        data = {
            "version": __version__,
            "supervisor": {"running": running, "pid": os.getpid(), "started": self.started.isoformat(),
                           "updated": dt.datetime.now(dt.timezone.utc).isoformat(),
                           "max_parallel": self.gcfg.max_parallel},
            "gate": self.last_gate,
            "usage": None if not usage else {
                "summary": usage.summary(),
                "windows": [{"name": "session" if i == 0 and usage.session else "week", "pct": w.pct,
                             "resets": w.resets.isoformat() if w.resets else None}
                            for i, w in enumerate(usage.windows)],
                "reserve_for_me": self.sub_budget.cfg.billing.reserve_for_me,
            },
            "projects": {name: dict(zip(("state", "detail"), e.project_state())) for name, e in self.engines.items()},
        }
        path = state_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1))
        tmp.replace(path)

    # --------------------------------------------------------------- restart
    def maybe_restart(self) -> None:
        """koi merged a change to its own code: update the install (if install.sh made it), restart if it imports."""
        for e in self.engines.values():
            e.self_updated = False
        any_engine = next(iter(self.engines.values()))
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
        any_engine.notify("koi updated itself and is restarting.", kind="self_update")
        self.restart_requested = True
