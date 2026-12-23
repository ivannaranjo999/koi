"""Starting kAI for the dashboard, which has no Docker access: it queues a `kai_start` request and the supervisor
runs `container.ensure()` in a background thread, because building the image takes minutes.

Progress goes to `state/kai.json`: `{"state": "starting" | "started" | "error", "message", "updated"}`.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
import tempfile
import threading

from koi import paths
from koi import config as config_mod

KIND = "kai_start"
STALE = dt.timedelta(minutes=15)  # a start that takes longer has died

_lock = threading.Lock()
_thread: threading.Thread | None = None


def pending() -> bool:
    """Whether a request waits for the supervisor."""
    return any(paths.requests_dir().glob(f"*-{KIND}.json"))


def write_status(state: str, message: str = "") -> None:
    path = paths.kai_status_json()
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"state": state, "message": message, "updated": dt.datetime.now(dt.timezone.utc).isoformat()}
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".kai-")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def read_status() -> tuple[str, str, dt.timedelta]:
    """(state, message, age) of the last start; state is "" when there was none or the file is broken."""
    try:
        data = json.loads(paths.kai_status_json().read_text())
        age = dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(data["updated"])
        return str(data["state"]), str(data.get("message") or ""), age
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return "", "", dt.timedelta(0)


def _without_secrets(text: str) -> str:
    values = [os.environ.get(name) for name in config_mod.SECRET_NAMES]
    values += config_mod.read_dotenv(paths.secrets_env()).values()
    for value in sorted({v for v in values if v and len(v) >= 4}, key=len, reverse=True):
        text = text.replace(value, "***")
    return text


def _run() -> None:
    from koi.kai import container

    try:
        container.ensure(building=lambda: write_status("starting", "building kAI's image, which takes a few minutes"))
        write_status("started")
    except Exception as e:
        message = _without_secrets(str(e) if isinstance(e, RuntimeError) else f"{type(e).__name__}: {e}")
        print(f"[koi] kAI did not start: {message}", file=sys.stderr, flush=True)
        write_status("error", message)


def start() -> str:
    """Handle a `kai_start` request without waiting for the container. One start at a time."""
    global _thread
    with _lock:
        if _thread is not None and _thread.is_alive():
            return "kAI is already starting"
        write_status("starting", "starting kAI")  # before the request file goes, so the dashboard sees no gap
        _thread = threading.Thread(target=_run, name="koi-kai-start", daemon=True)
        _thread.start()
    return "starting kAI"
