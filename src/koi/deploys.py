"""What koi knows about each deploy environment, and when one is due (T-461). No Engine, no processes, no AI.

Store keys (JSON): `deploy:<env>` = its state, `deploy_request:<env>` = the last request of a person,
`deploy_envs` = the environments seen at the last tick. Only the running koi writes the first and the last; other
processes (CLI, dashboard) read them and call `request`.

State: `after` + `handled` + `handled_tag` (the trigger and the commit it was last handled for), `state` (running | ok |
failed), `step` (deploy | health), `sha`, `tag`, `by`, `started`, `finished`, `duration_s`, `result`, `output`, `log`,
`good_sha`, `good_tag` (last good deploy), `open` (a failure nobody handled yet).
"""
from __future__ import annotations

import datetime as dt
import json
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path

from koi import gitops
from koi.deploy_config import DeployEnv
from koi.release import latest_tag, parse_version
from koi.store import Store

KNOWN_KEY = "deploy_envs"
KEEP_LOGS = 20  # deploy folders kept per environment


def now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def seconds_since(iso: str | None) -> float:
    try:
        return (now() - dt.datetime.fromisoformat(iso or "")).total_seconds()
    except ValueError:
        return 0.0


# ------------------------------------------------------------------ store
def _json(store: Store, key: str, kind: type):
    try:
        value = json.loads(store.get(key) or "null")
    except ValueError:
        value = None
    return value if isinstance(value, kind) else kind()


def load(store: Store, env: str) -> dict:
    return _json(store, f"deploy:{env}", dict)


def save(store: Store, env: str, state: dict) -> None:
    store.set(f"deploy:{env}", json.dumps(state))


def known(store: Store) -> list[str]:
    return _json(store, KNOWN_KEY, list)


def set_known(store: Store, names: list[str]) -> None:
    if names != known(store):
        store.set(KNOWN_KEY, json.dumps(names))


def request(store: Store, env: str, by: str) -> dict:
    """A person asks for a deploy; the running koi starts it. A newer request replaces one that has not started."""
    req = {"id": uuid.uuid4().hex, "by": by, "at": now().isoformat(timespec="seconds")}
    store.set(f"deploy_request:{env}", json.dumps(req))
    return req


def pending_request(store: Store, env: str, state: dict) -> dict | None:
    """The request that was not handled yet. Its id goes into the state in the same write that starts the deploy, so
    a crash neither loses nor repeats it."""
    req = _json(store, f"deploy_request:{env}", dict)
    return req if req.get("id") and req["id"] != state.get("request") else None


def forget(store: Store, env: str) -> None:
    """The environment left the settings: when it comes back it counts as new. Its history stays."""
    state = load(store, env)
    state.update(after=None, handled=None, handled_tag=None)
    if (req := pending_request(store, env, state)):
        state["request"] = req["id"]
    save(store, env, state)


# ------------------------------------------------------------------ target
@dataclass(frozen=True)
class Target:
    sha: str = ""  # empty: nothing to deploy yet (no release)
    tag: str = ""

    @property
    def label(self) -> str:
        return label(self.sha, self.tag)


def label(sha: str | None, tag: str | None) -> str:
    short = (sha or "")[:7]
    return f"{tag} ({short})" if tag else short


def release_target(repo: Path) -> Target:
    """The highest `vX.Y.Z` tag. A git failure raises (`gitops.last_tag` would say "no tag", and the next tick
    would then take an old release for a new one)."""
    tag = latest_tag(gitops.git("tag", "--list", "v*", cwd=repo).split())
    return Target(gitops.git("rev-parse", f"refs/tags/{tag}^{{commit}}", cwd=repo), tag) if tag else Target()


def due(env: DeployEnv, state: dict, target: Target) -> bool:
    """Did the trigger happen since the last time? Never for a commit that was handled, whatever came of it."""
    if env.after == "manual" or not target.sha or target.sha == state.get("handled"):
        return False
    if env.after == "release" and state.get("handled_tag"):  # a deleted tag must not bring back an older release
        return (parse_version(target.tag) or ()) >= (parse_version(state["handled_tag"]) or ())
    return True


# ------------------------------------------------------------------ folders
def new_folder(root: Path, env: str) -> Path:
    """A private folder for the logs of one deploy; the oldest ones of this environment are removed."""
    parent = root / env
    parent.mkdir(parents=True, exist_ok=True)
    root.chmod(0o700)
    for old in sorted(p for p in parent.iterdir() if p.is_dir())[:-(KEEP_LOGS - 1)]:
        shutil.rmtree(old, ignore_errors=True)
    folder = parent / now().strftime("%Y%m%d-%H%M%S-%f")
    folder.mkdir()
    return folder
