"""Device pairing store: pairing codes, device tokens, rate limiting. Pure (no HTTP), thread-safe.

Codes and tokens are stored only as sha256 hashes in `paths.devices_file()` (mode 600, atomic
write). A missing or corrupt file is an empty store. Times are epoch seconds; `now` is injectable.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import tempfile
import threading
import time
from pathlib import Path

from . import fixed_values, paths

ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I/L
CODE_LEN = 8
MAX_CODES = 3
LABEL_MAX = 60
LAST_SEEN_EVERY = 60

_lock = threading.RLock()


def _hash(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def _norm(code: str) -> str:
    return "".join(c for c in str(code).upper() if c.isalnum())


def _load(path: Path) -> dict:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    codes = [c for c in data.get("codes", []) if isinstance(c, dict) and "hash" in c and "expires" in c]
    devs = [d for d in data.get("devices", []) if isinstance(d, dict) and "id" in d and "token_hash" in d]
    return {"codes": codes, "devices": devs}


def _save(path: Path, data: dict, now: float) -> None:
    data["codes"] = [c for c in data["codes"] if _num(c["expires"]) > now]
    data["devices"] = [d for d in data["devices"] if _num(d.get("expires")) > now]
    write_private(path, data)


def write_private(path: Path, data: dict) -> None:
    """Write JSON atomically, readable by the owner only (mode 600)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".devices-")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(data, f)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _num(v) -> float:
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else 0.0


def new_pairing_code(ttl: int = 300, now: float | None = None) -> str:
    """One-time code like `ABCD-2345`, valid `ttl` seconds; at most 3 live (oldest dropped)."""
    now = time.time() if now is None else now
    raw = "".join(secrets.choice(ALPHABET) for _ in range(CODE_LEN))
    with _lock:
        path = paths.devices_file()
        data = _load(path)
        live = sorted((c for c in data["codes"] if _num(c["expires"]) > now), key=lambda c: _num(c["expires"]))
        live.append({"hash": _hash(raw), "expires": now + ttl})
        data["codes"] = live[-MAX_CODES:]
        _save(path, data, now)
    return f"{raw[:4]}-{raw[4:]}"


def redeem(code: str, label: str, now: float | None = None, ttl_days: float | None = None) -> tuple[str, str] | None:
    """Consume a valid code and return (device_id, token); None for a wrong or expired code."""
    now = time.time() if now is None else now
    h = _hash(_norm(code))
    with _lock:
        path = paths.devices_file()
        data = _load(path)
        hit = None
        for c in data["codes"]:  # compare against all, no early exit
            if hmac.compare_digest(c["hash"], h) and _num(c["expires"]) > now:
                hit = c
        if hit is None:
            return None
        data["codes"].remove(hit)
        token = secrets.token_urlsafe(32)
        dev_id = secrets.token_hex(4)
        while any(d["id"] == dev_id for d in data["devices"]):
            dev_id = secrets.token_hex(4)
        data["devices"].append({
            "id": dev_id, "token_hash": _hash(token), "label": str(label or "")[:LABEL_MAX],
            "created": now, "last_seen": now, "expires": now + (fixed_values.DEVICE_DAYS if ttl_days is None else ttl_days) * 86400,
        })
        _save(path, data, now)
    return dev_id, token


def _public(d: dict) -> dict:
    return {k: d.get(k) for k in ("id", "label", "created", "last_seen", "expires")}


def check(token: str, now: float | None = None) -> dict | None:
    """The device (without token material) for a valid token, else None. Updates last_seen at most once a minute."""
    if not token or not isinstance(token, str):
        return None
    now = time.time() if now is None else now
    h = _hash(token)
    with _lock:
        path = paths.devices_file()
        data = _load(path)
        found = None
        for d in data["devices"]:
            if hmac.compare_digest(str(d["token_hash"]), h):
                found = d
        if found is None or _num(found.get("expires")) <= now:
            return None
        if now - _num(found.get("last_seen")) >= LAST_SEEN_EVERY:
            found["last_seen"] = now
            _save(path, data, now)
        return _public(found)


def new_token(device_id: str, now: float | None = None) -> tuple[dict, str] | None:
    """Give a paired device a new token and end its old one; the expiry stays. None when it is revoked or expired."""
    now = time.time() if now is None else now
    with _lock:
        path = paths.devices_file()
        data = _load(path)
        found = next((d for d in data["devices"] if d["id"] == device_id and _num(d.get("expires")) > now), None)
        if found is None:
            return None
        token = secrets.token_urlsafe(32)
        found.update(token_hash=_hash(token), last_seen=now)
        _save(path, data, now)
        return _public(found), token


def list_devices(now: float | None = None) -> list[dict]:
    now = time.time() if now is None else now
    with _lock:
        return [_public(d) for d in _load(paths.devices_file())["devices"] if _num(d.get("expires")) > now]


def revoke(device_id: str, now: float | None = None) -> bool:
    now = time.time() if now is None else now
    with _lock:
        path = paths.devices_file()
        data = _load(path)
        keep = [d for d in data["devices"] if d["id"] != device_id]
        if len(keep) == len(data["devices"]):
            return False
        data["devices"] = keep
        _save(path, data, now)
        return True


def revoke_all(now: float | None = None) -> int:
    now = time.time() if now is None else now
    with _lock:
        path = paths.devices_file()
        data = _load(path)
        n = len(data["devices"])
        data["devices"] = []
        _save(path, data, now)
        return n


class RateLimiter:
    """Pairing failures: `per_ip` per window per client, plus a `total` cap across all clients."""

    def __init__(self, per_ip: int = 5, total: int = 30, window: float = 600, clock=time.time):
        self.per_ip, self.total, self.window, self.clock = per_ip, total, window, clock
        self._ip: dict[str, list[float]] = {}
        self._all: list[float] = []
        self._lock = threading.Lock()

    def _prune(self, ip: str | None = None) -> None:
        cut = self.clock() - self.window
        self._all = [t for t in self._all if t > cut]
        for k in [ip] if ip is not None else list(self._ip):
            v = [t for t in self._ip.get(k, []) if t > cut]
            if v:
                self._ip[k] = v
            else:
                self._ip.pop(k, None)

    def locked(self, ip: str) -> bool:
        with self._lock:
            self._prune(ip)
            return len(self._ip.get(ip, [])) >= self.per_ip or len(self._all) >= self.total

    def fail(self, ip: str) -> None:
        with self._lock:
            self._prune(ip)
            now = self.clock()
            self._ip.setdefault(ip, []).append(now)
            self._all.append(now)
