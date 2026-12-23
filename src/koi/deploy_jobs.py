"""Deploys seen as jobs (`deploy-<env>`): list rows, history, "deploy it" requests and open failures (T-462).

Only reads the state `koi.deploys` keeps and queues requests: the running koi does the deploying, so nothing here
starts a process. A dismissed failure has its own store key, because only the running koi may write the state.
"""
from __future__ import annotations

from types import SimpleNamespace

from koi import deploys
from koi.deploy_config import KEY, DeployEnv
from koi.store import Store

PREFIX = "deploy-"
TICKET = "DEPLOY"  # pseudo ticket id of a failed deploy in Needs you
_SCHEDULE = {"merge": "after a merge", "release": "after a release", "manual": "by hand"}


def is_deploy(name: str | None) -> bool:
    return (name or "").startswith(PREFIX)


def environment(cfg, name: str) -> DeployEnv:
    """The environment behind `deploy-<env>`; ValueError when the project has none of that name."""
    env = cfg.deploy.get(name[len(PREFIX):])
    if env is None:
        have = f"deploy environments: {', '.join(cfg.deploy)}" if cfg.deploy else f"this project has no {KEY}"
        raise ValueError(f"unknown environment {name[len(PREFIX):]!r} ({have})")
    return env


def rows(cfg, store: Store) -> list[dict]:
    """One row per environment, with the keys of `routines.overview`."""
    out = []
    for env in cfg.deploy.values():
        state = deploys.load(store, env.name)
        status, result = state.get("state"), state.get("result") or None
        ok = {"ok": True, "failed": False}.get(status)
        out.append({
            "name": PREFIX + env.name, "title": f"Deploy to {env.name}", "kind": "deploy",
            "schedule": _SCHEDULE[env.after], "enabled": True, "reason": f"on: {KEY}.{env.name}", "setting": None,
            "running": status == "running", "last_run": state.get("started"), "next_run": None,
            "last_result": result, "last_ok": ok, "last_error": result if ok is False else None,
            "duration_s": state.get("duration_s"), "runnable": True,
            "chip": "failing" if _open(store, env.name, state) else "ok"})
    return out


def history(cfg, store: Store, name: str, limit: int = 20) -> list[dict]:
    """Newest first: the starts and results of one environment."""
    environment(cfg, name)
    prefix = f"{name}:"
    found = store.db.execute(
        "SELECT ts, kind, message FROM events WHERE kind IN ('deploy_start', 'deploy') "
        "AND substr(message, 1, ?) = ? ORDER BY id DESC LIMIT ?", (len(prefix), prefix, max(1, int(limit)))).fetchall()
    return [{"ts": r[0], "kind": r[1], "message": r[2]} for r in found]


def queue(cfg, store: Store, name: str, running: bool, by: str = "you") -> str:
    """Ask the running koi for one deploy; ValueError when one already runs or waits."""
    env = environment(cfg, name)
    state = deploys.load(store, env.name)
    if state.get("state") == "running" and running:
        raise ValueError(f"{name} is already running")
    if deploys.pending_request(store, env.name, state):
        raise ValueError(f"{name} is already queued")
    deploys.request(store, env.name, by)
    return f"{name} queued: koi starts it within seconds" if running else \
        f"{name} queued; koi is not running: it deploys when koi starts"


# ------------------------------------------------------------------ Needs you
def _dismissed_key(env: str) -> str:
    return f"deploy_dismissed:{env}"


def _open(store: Store, env: str, state: dict) -> bool:
    return (state.get("state") == "failed" and bool(state.get("open"))
            and store.get(_dismissed_key(env)) != state.get("finished"))


def failures(cfg, store: Store) -> list[dict]:
    """Needs you rows (shaped like human actions) for the deploys that failed and nobody handled."""
    out = []
    for env in cfg.deploy.values():
        state = deploys.load(store, env.name)
        if _open(store, env.name, state):
            out.append({"id": env.name, "blocking": False,
                        "what": f"deploy to {env.name} failed: {state.get('result') or 'no reason recorded'}",
                        "why": "koi does not try this commit again by itself",
                        "how": f"koi job run {PREFIX}{env.name}"})
    return out


def todo_rows(cfg, store: Store) -> list[tuple[SimpleNamespace, dict]]:
    """The failures shaped like `ops.open_human_actions`: (ticket, action)."""
    return [(SimpleNamespace(id=TICKET), f) for f in failures(cfg, store)]


def dismiss(cfg, store: Store, env: str) -> None:
    """A person handled the failure without deploying. KeyError when there is none."""
    if not any(f["id"] == env for f in failures(cfg, store)):
        raise KeyError(f"no failed deploy {env!r} on {TICKET}")
    store.set(_dismissed_key(env), deploys.load(store, env)["finished"])
