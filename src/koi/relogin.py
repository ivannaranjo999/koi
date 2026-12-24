"""Sign a paired phone in again after its browser dropped the cookie: requests, codes, and the text that shows them.

The phone asks (`start`) and gets a random request key; a person reads a 6-digit code on the computer (`koi status`,
the Phone dialog) or in Telegram and types it on the phone (`finish`). Only key and code together sign in, so the
code alone, which is stored readable to be shown, is worth nothing to anyone else. The request key is stored as a hash.
A sign-in never adds a device or time: the device keeps its id and expiry, gets a new token, and the old one ends.

Only the dashboard writes `paths.logins_file()`; `koi status` and the supervisor just read it. Times are epoch seconds.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import secrets
import threading
import time

from koi import devices, paths

TTL = 300
MAX_TRIES = 5
_lock = threading.RLock()


def _hash(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def _load(now: float) -> list[dict]:
    """The live requests, oldest first; a missing or damaged file is empty."""
    try:
        rows = json.loads(paths.logins_file().read_text())["requests"]
        return [r for r in rows if r["expires"] > now and r["tries"] < MAX_TRIES
                and all(isinstance(r[k], str) for k in ("device", "label", "key_hash", "code"))]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def _save(rows: list[dict]) -> None:
    devices.write_private(paths.logins_file(), {"requests": rows})


def _find(device: str, name: str, now: float) -> dict | None:
    """The paired device with this id; without an id, the only one with this name. An id that is not paired (revoked)
    never falls back to the name: that could be another phone."""
    known = devices.list_devices(now)
    want = name.strip().casefold()
    if device:
        same = [d for d in known if d["id"] == device]
    else:
        same = [d for d in known if want and str(d["label"] or "").strip().casefold() == want]
    return same[0] if len(same) == 1 else None


def start(device: str = "", name: str = "", now: float | None = None) -> str:
    """A request key, always: the answer must not tell a stranger which phones are paired. The request (one per
    device, the newest) exists only for a paired device."""
    now = time.time() if now is None else now
    key = secrets.token_urlsafe(24)
    with _lock:
        found = _find(device, name, now)
        if found:
            rows = [r for r in _load(now) if r["device"] != found["id"]]
            _save(rows + [{"device": found["id"], "label": str(found["label"] or ""), "key_hash": _hash(key),
                           "code": f"{secrets.randbelow(10**6):06d}", "expires": now + TTL, "tries": 0}])
    return key


def finish(key: str, code: str, now: float | None = None) -> tuple[dict, str] | None:
    """(device, new token) for the right key and code; None otherwise. Works once; a revoked device gets nothing."""
    now = time.time() if now is None else now
    typed = "".join(c for c in code if c in "0123456789")
    with _lock:
        rows = _load(now)
        hit = next((r for r in rows if hmac.compare_digest(r["key_hash"], _hash(key))), None)
        if hit is None:
            return None
        right = hmac.compare_digest(hit["code"], typed)
        if right:
            rows.remove(hit)
        else:
            hit["tries"] += 1
        _save(rows)
        return devices.new_token(hit["device"], now) if right else None


def pending(now: float | None = None) -> list[dict]:
    """The codes to show: {id, device, code, text}; the text says how long. A phone revoked meanwhile is left out."""
    now = time.time() if now is None else now
    rows = _load(now)
    paired = {d["id"] for d in devices.list_devices(now)} if rows else set()
    return [{"id": r["key_hash"][:16], "device": r["device"], "code": r["code"],
             "text": text(r, now)} for r in rows if r["device"] in paired]


def text(r: dict, now: float) -> str:
    """The one sentence for a waiting sign-in, used by `koi status`, the Phone dialog and Telegram."""
    name = "".join(c for c in r["label"] if c.isprintable()).strip() or "A paired phone"
    return (f"{name} wants to sign in again: type {r['code'][:3]} {r['code'][3:]} on it "
            f"(valid {max(1, math.ceil((r['expires'] - now) / 60))} min). If that is not you, ignore this.")


class Teller:
    """Sends each new code to Telegram once. Lives in the supervisor; after a restart a live code may be sent again."""

    def __init__(self) -> None:
        self._told: set[str] = set()

    def tick(self, notifiers: list) -> None:
        rows = pending()
        new = [r for r in rows if r["id"] not in self._told]
        self._told = {r["id"] for r in rows}
        chats: set[int] = set()
        for n in notifiers if new else []:  # projects may share a chat: one message each
            n.private([r["text"] for r in new], skip=chats)
            chats |= set(n.chat_ids)
