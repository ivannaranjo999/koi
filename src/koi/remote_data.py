"""What koi knows about each `data.remote` source, when a fetch is due, and its folders (T-497). No Engine, no AI.

Store keys (JSON): `remote_data:<name>` = its state, `remote_data_request:<name>` = the last request of a person,
`remote_data_sources` = the sources seen at the last tick, `remote_data_dismissed:<name>` = the failure a person
dismissed. Only the running koi writes the state and the sources; other processes (CLI, dashboard) read them and call
`request` and `dismiss`.

State: `state` (running | ok | failed), `started`, `finished`, `duration_s`, `result`, `output` (redacted end of the
log), `timeout_min`, `request` (the last one handled), `fetched` (start of the last good fetch), `swapping` (the new
copy is good and is being put in place), `open` (no good fetch since the last failure), `failure` (`result`, `output` and `finished` of that failure; it stays
while a retry runs).

Folders under `paths.remote_data_dir(project)/<name>/`: `current/` (last good copy), `new/` (being fetched), `old/`
(only during a swap), `run/` (script, log and exit code of the last fetch).
"""
from __future__ import annotations

import datetime as dt
import json
import os
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from koi import config_secrets, mount_copy, paths, times
from koi.deploys import _json, now, seconds_since
from koi.remote_data_config import RemoteData
from koi.store import Store

KNOWN_KEY = "remote_data_sources"


@dataclass(frozen=True)
class RemoteCopy:
    """What a run may get of one source."""
    name: str
    folder: Path | None = None  # None = no good copy yet
    fetched: str = ""  # readable, UTC


# ------------------------------------------------------------------ store
def load(store: Store, name: str) -> dict:
    return _json(store, f"remote_data:{name}", dict)


def save(store: Store, name: str, state: dict) -> None:
    store.set(f"remote_data:{name}", json.dumps(state))


def known(store: Store) -> list[str]:
    return _json(store, KNOWN_KEY, list)


def set_known(store: Store, names: list[str]) -> None:
    if names != known(store):
        store.set(KNOWN_KEY, json.dumps(names) if names else None)


def request(store: Store, name: str, by: str) -> dict:
    """A person asks for a fetch; the running koi starts it at its next tick."""
    req = {"id": uuid.uuid4().hex, "by": by, "at": now().isoformat(timespec="seconds")}
    store.set(f"remote_data_request:{name}", json.dumps(req))
    return req


def pending_request(store: Store, name: str, state: dict) -> dict | None:
    """The request that was not handled yet. Its id goes into the state in the write that starts the fetch."""
    req = _json(store, f"remote_data_request:{name}", dict)
    return req if req.get("id") and req["id"] != state.get("request") else None


def forget(store: Store, name: str, folder: Path) -> None:
    """The source left the settings: its data and its state go away."""
    mount_copy.discard([folder])
    store.set(f"remote_data:{name}", None)
    store.set(f"remote_data_request:{name}", None)
    store.set(_dismissed_key(name), None)


def _dismissed_key(name: str) -> str:
    return f"remote_data_dismissed:{name}"


def failure(state: dict) -> dict | None:
    """The last failure when no good fetch came after it: `result`, `output`, `finished`."""
    if not state.get("open"):
        return None
    if state.get("failure"):
        return state["failure"]
    # saved by v0.11.0, which kept no `failure`
    return {k: state.get(k) for k in ("result", "output", "finished")} if state.get("state") == "failed" else None


def open_failure(store: Store, name: str, state: dict) -> dict | None:
    """The `failure` that nobody dismissed."""
    found = failure(state)
    return found if found and store.get(_dismissed_key(name)) != found.get("finished") else None


def dismiss(store: Store, name: str, found: dict) -> None:
    store.set(_dismissed_key(name), found.get("finished"))


def kept_text(state: dict) -> str:
    """What agents have after a failure, with a time token (`koi.times`)."""
    when = times.token(state.get("fetched"))
    return f"agents keep using the copy from {when}" if when else "agents have no copy yet"


def due(source: RemoteData, state: dict, requested: bool = False) -> bool:
    """Never tried, asked for, or `every_hours` since the last try, whatever came of it."""
    return requested or not state.get("started") or seconds_since(state["started"]) >= source.every_hours * 3600


# ------------------------------------------------------------------ folders
def source_dir(project: str, name: str) -> Path:
    return (paths.remote_data_dir(project) / name).absolute()  # the command runs in another folder


def make_folders(folder: Path) -> tuple[Path, Path]:
    """Empty, private `new/` and `run/` for one fetch. Raises when an older one cannot be removed."""
    folder.mkdir(parents=True, exist_ok=True)
    for private in (folder.parent, folder):
        private.chmod(0o700)
    new, run = folder / "new", folder / "run"
    mount_copy.discard([new, run])
    for made in (new, run):
        made.mkdir(mode=0o700)
    return new, run


def has_files(new: Path) -> bool:
    """At least one real file: links alone would give agents nothing."""
    if new.is_symlink():
        return False
    return any(os.path.isfile(p) and not os.path.islink(p)
               for root, _dirs, files in os.walk(new) for p in (os.path.join(root, f) for f in files))


def swap(folder: Path) -> None:
    """Put `new/` in place of `current/` by renames. Safe to call again after an interruption at any point:
    `old/` is deleted only while `current/` exists."""
    current, new, old = folder / "current", folder / "new", folder / "old"
    if new.exists():
        if current.exists():
            mount_copy.discard([old])
            current.rename(old)
        new.rename(current)
    if current.exists():
        mount_copy.discard([old])


def repair(folder: Path) -> None:
    """After a swap that failed halfway: the last good copy goes back to its place."""
    current, old = folder / "current", folder / "old"
    if old.is_dir() and not current.exists():
        old.rename(current)


# ------------------------------------------------------------------ for the command and the runs
def env_file_names() -> set[str]:
    """Every variable name in koi's `.env` files: koi loads them all into its own environment, also ones it has no
    list of (tokens of MCP servers)."""
    files = [paths.secrets_env(), *paths.projects_config_dir().glob("*.env")]
    return {name for f in files for name in config_secrets.read_dotenv(f)} | set(config_secrets._from_files)


def copies(cfg: Any, store: Store) -> list[RemoteCopy]:
    """The sources of this project with their last good copy, for `mounts.for_run`."""
    out = []
    for name in cfg.remote_data:
        folder = source_dir(cfg.name, name)
        # `old/`: koi was killed in the middle of a swap and has not ticked since
        found = next((f for f in (folder / "current", folder / "old") if f.is_dir()), None)
        fetched = load(store, name).get("fetched")
        if found is None or not fetched:
            out.append(RemoteCopy(name))
            continue
        when = dt.datetime.fromisoformat(fetched).astimezone(dt.timezone.utc)
        out.append(RemoteCopy(name, found, when.strftime("%Y-%m-%d %H:%M UTC")))
    return out
