"""Helpers shared by the dashboard modules (T-351): errors, clock, state file, project lookup."""

from __future__ import annotations

import datetime as dt
import json
import os
import re
from http import HTTPStatus
from pathlib import Path
from koi import config as config_mod
from koi.supervisor import state_path


STATIC = Path(__file__).resolve().parent / "static"


class ApiError(Exception):
    def __init__(self, status: int, message: str, errors: list[str] | None = None):
        super().__init__(message)
        self.status = status
        self.errors = errors


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _pid_alive(pid) -> bool:
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def is_fresh(sup: dict) -> bool:
    """Whether the supervisor wrote its part of state.json in the last minute."""
    try:
        return _now() - dt.datetime.fromisoformat(sup.get("updated")) < dt.timedelta(seconds=60)
    except (TypeError, ValueError):
        return False


def read_state() -> dict:
    try:
        data = json.loads(state_path().read_text())
    except (OSError, json.JSONDecodeError):
        return {"supervisor": {"running": False}, "projects": {}}
    sup = data.get("supervisor") or {}
    fresh = is_fresh(sup)
    running = bool(sup.get("running"))
    sup["running"] = running and fresh
    if running and not fresh and _pid_alive(sup.get("pid")):
        sup["running"] = sup["busy"] = True  # alive but silent for a while (a long step): busy, not stopped
    data["supervisor"] = sup
    return data


def load_project(name: str) -> config_mod.Config:
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", name or ""):
        raise ApiError(HTTPStatus.NOT_FOUND, "no such project")
    if not config_mod.exists(name):
        raise ApiError(HTTPStatus.NOT_FOUND, "no such project")
    return config_mod.load(name)


def _iso_local(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return dt.datetime.fromisoformat(value).astimezone().isoformat(timespec="seconds")
    except ValueError:
        return value


def _part(warnings: list[str], label: str, fn, default):
    """Run one part of a ticket's detail. On failure: `default`, plus a message in `warnings`, never a 500."""
    try:
        return fn()
    except Exception as e:
        warnings.append(f"{label} unavailable: {type(e).__name__}: {e}"[:300])
        return default


def _text(body: dict, key: str, limit: int = 4000, required: bool = True) -> str | None:
    value = body.get(key)
    if value is None or not str(value).strip():
        if required:
            raise ApiError(HTTPStatus.BAD_REQUEST, f"{key} is required")
        return None
    return str(value).strip()[:limit]
