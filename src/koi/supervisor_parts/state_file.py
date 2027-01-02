"""state.json of Supervisor: what it says about the gate, speed and usage, and how it is written; also the paths and request
files other processes use to talk to `koi up`."""

from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path

from koi import __version__, budget as budget_mod, limit_reasons, paths, run_load
from koi import pause as pause_mod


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


class StateMixin:
    # ------------------------------------------------------------------ state
    def _gate_info(self, gate, max_parallel: int, running: int = 0) -> dict:
        """Structured gate for state.json: why koi runs fewer agents than allowed."""
        kind = gate.kind or ("full" if gate.allowed >= max_parallel else "")
        cap = min(max_parallel, self.gcfg.max_agents_total or max_parallel)
        message = gate.message or gate.reason
        if kind == "full" and cap < max_parallel:  # max_agents_total is the real ceiling
            message = message.replace(f"all {max_parallel} agents", f"all {cap} agents (max_agents_total)", 1)
        elif cap < max_parallel:  # slow-down messages: show the real ceiling
            message = message.replace(f"of {max_parallel} agents", f"of {cap} agents", 1)
        return {"kind": kind, "allowed": min(gate.allowed, cap), "max": cap,
                # unclamped by max_agents_total: speed.speed_info scales the gate's scope to whole-koi numbers with them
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
        """What `speed.speed_sentence` needs besides the gate: agents running, the ceiling, pause, file cap."""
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

    def _scope_max(self, engines: list) -> int:
        """The `max_parallel` that the gate of the shared budget speaks of, whichever of `engines` comes first."""
        return self._shared_max() or engines[0].cfg.billing.max_parallel

    def ceiling(self, clamp: bool = True) -> int:
        """Most agents koi may run at once across every project: each project's max_parallel, summed;
        the shared subscription budget caps its projects together at the largest of theirs; max_agents_total caps all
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

    def container_runs(self) -> list[run_load.Run]:
        """The active runs in agent containers; none of a project while its Docker gate is closed."""
        found: list[run_load.Run] = []
        for name, e in self.engines.items():
            try:
                if getattr(getattr(e, "runner", None), "kind", "") == "docker" and not e._runner_gate_closed():
                    found += run_load.in_containers(name, e.store.active_runs())
            except Exception:  # noqa: BLE001 - e.g. its database is gone: one project must never stop the others
                continue
        return found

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
            **self.load.state(),
        }
        path = state_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        with self._state_lock:
            tmp.write_text(json.dumps(data, indent=1))
            tmp.replace(path)
