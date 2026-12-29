"""Starting kAI for the dashboard, which has no Docker access: it queues a `kai_start` request and the supervisor
runs `container.ensure()` in a background thread, because building the image takes minutes.

Progress goes to `state/kai.json`: `{"state": "starting" | "started" | "error", "message", "updated"}`.
A project made in the dashboard also gets a setup chat (`start_setup`). When that fails, the reason is one more result in
`state/requests/done/`, which the page shows.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
import tempfile
import threading

from koi import paths
from koi import config as config_mod, config_secrets
from koi.board import Board

KIND = "kai_start"
STALE = dt.timedelta(minutes=15)  # a start that takes longer has died

_lock = threading.Lock()
_thread: threading.Thread | None = None
_running = False  # the thread will look at _again before it ends
_again = False  # a project came while kAI was starting: its repository is not mounted yet
_setups: dict[str, str] = {}  # project -> opening prompt of its setup chat, until kAI is there to open it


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
    values = [os.environ.get(name) for name in config_secrets.SECRET_NAMES]
    values += config_secrets.read_dotenv(paths.secrets_env()).values()
    for value in sorted({v for v in values if v and len(v) >= 4}, key=len, reverse=True):
        text = text.replace(value, "***")
    return text


def _reason(e: Exception) -> str:
    return _without_secrets(str(e) if isinstance(e, RuntimeError) else f"{type(e).__name__}: {e}")


def _setup_failed(name: str, why: str, next_step: str) -> None:
    """Tell the page, as a result of the request that made the project."""
    done = paths.requests_dir() / "done"
    done.mkdir(parents=True, exist_ok=True)
    file = done / f"{dt.datetime.now():%Y%m%d-%H%M%S-%f}-kai_setup.json"
    message = (f"kAI could not set up {name}: {why.rstrip('.')}. The project and your idea are there, and the team works "
               f"on it without kAI. {next_step}")
    file.write_text(json.dumps({"ok": False, "message": message, "request": file.name, "setup": name}))


def _start_once() -> None:
    from koi.kai import container, opening

    with _lock:
        setups = {n: p for n, p in _setups.items() if config_mod.exists(n)}
    try:
        if setups:
            container.check_docker()
        container.ensure(building=lambda: write_status("starting", "building kAI's image, which takes a few minutes"))
        write_status("started")
        problem = opening.wait_for_session() if setups else None
        if problem:
            raise RuntimeError(problem)
    except Exception as e:
        message = _reason(e)
        print(f"[koi] kAI did not start: {message}", file=sys.stderr, flush=True)
        write_status("error", message)
        for name in setups:  # they stay in _setups: the next start opens them
            _setup_failed(name, message, "To set it up by talking, fix that and open kAI again.")
        return
    for name, prompt in setups.items():
        with _lock:
            _setups.pop(name, None)
        try:
            container.new_window(name, prompt)
        except Exception as e:
            message = _reason(e)
            print(f"[koi] no setup chat for {name}: {message}", file=sys.stderr, flush=True)
            _setup_failed(name, message, f'To set it up by talking, open kAI and say "set up {name}".')


def _run() -> None:
    global _again, _running
    while True:
        try:
            _start_once()
        except Exception as e:  # e.g. a full disk: the next request must be able to start again
            print(f"[koi] kAI's start failed: {_reason(e)}", file=sys.stderr, flush=True)
        with _lock:
            if not _again:
                _running = False
                return
            _again = False


def start(setup: tuple[str, str] | None = None) -> str:
    """Handle a `kai_start` request without waiting for the container. One start at a time. `setup`: the project and
    the prompt of a setup chat to open when kAI is there."""
    global _thread, _running, _again
    with _lock:
        if setup:
            _setups[setup[0]] = setup[1]
        if _running:
            _again = _again or setup is not None
            return "kAI is already starting"
        write_status("starting", "starting kAI")  # before the request file goes, so the dashboard sees no gap
        _thread = threading.Thread(target=_run, name="koi-kai-start", daemon=True)
        _thread.start()
        _running, _again = True, False
    return "starting kAI"


def start_setup(name: str, tool: str, idea: str) -> str | None:
    """Open a setup chat for the project that was just made from `idea`; returns at once. Returns why kAI is not
    opened, else None. Never raises: the project is there whatever happens here."""
    from koi.kai import opening, setup

    try:
        why = opening.needs_claude(tool)
        if why:
            return why
        cfg = config_mod.load(name)
        ticket = Board.for_config(cfg).tickets()[0].id
        start((name, setup.idea_prompt(name, cfg.repo, idea, ticket)))
        return None
    except Exception as e:
        return _reason(e)
