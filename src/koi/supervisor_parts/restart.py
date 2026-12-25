"""Self-restart of Supervisor: after koi merged a change to its own code, update the install, smoke-test it and restart."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from typing import TYPE_CHECKING

from koi import config as config_mod, lifecycle, push_text

if TYPE_CHECKING:  # type hints only: the mixins never import the hub or the engine
    from koi.engine import Engine

RESTART_WAIT_MIN = 10  # how long a restart waits for merge tests that are running
SMOKE_TIMEOUT = 60  # seconds for `koi smoke` with the new code


def _run_smoke() -> subprocess.CompletedProcess:
    """Run the new code's read-only probe against the real KOI_HOME (same interpreter and environment)."""
    return subprocess.run([sys.executable, "-m", "koi", "smoke"], capture_output=True, text=True,
                          timeout=SMOKE_TIMEOUT, env=os.environ.copy())


def _redact(text: str, extra: tuple[str, ...] = ()) -> str:
    """Hide secret values (environment and per-project) that might appear in the probe's output."""
    for value in (*(os.environ.get(k) for k in config_mod.SECRET_NAMES), *extra):
        if value and len(value) >= 4:
            text = text.replace(value, "***")
    return text


class RestartMixin:
    # --------------------------------------------------------------- restart
    def smoke_check(self) -> tuple[bool, str]:
        """Does the new code still load every project this supervisor runs? Returns (ok, reason)."""
        try:
            proc = self.smoke_fn()
        except subprocess.TimeoutExpired:
            return False, f"`koi smoke` did not finish within {SMOKE_TIMEOUT} s"
        except OSError as e:
            return False, f"`koi smoke` could not start: {e}"
        secrets = tuple(v for e in self.engines.values()
                        for v in (getattr(getattr(e, "cfg", None), "secrets", None) or {}).values())
        tail = _redact((proc.stderr or "")[-800:], secrets).strip()
        if proc.returncode != 0:
            return False, f"`koi smoke` exited with {proc.returncode}:\n{tail}"
        try:
            found = json.loads(proc.stdout)["projects"]
            if not isinstance(found, dict):
                raise TypeError("projects is not an object")
        except (ValueError, KeyError, TypeError) as e:
            return False, f"`koi smoke` printed something unexpected ({e}):\n{tail}"
        problems = []
        for name in sorted(self.engines):
            if name not in found:
                problems.append(f"{name}: not found")
            elif found[name] != "ok":
                problems.append(f"{name}: {_redact(str(found[name]), secrets)}")
        if problems:
            return False, "projects that would stop loading:\n" + "\n".join(problems)
        return True, ""

    def _checkout_head(self, engines: list[Engine]) -> str | None:
        """HEAD of the checkout koi updated (to retry the smoke test only after a new update)."""
        for e in engines:
            repo = getattr(getattr(e, "cfg", None), "repo", None)
            if repo is None:
                continue
            r = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True)
            if r.returncode == 0:
                return r.stdout.strip()
        return None

    def _restart_waits(self) -> bool:
        """A restart stops the merge tests that are running, and they start over. Wait for them, but at most
        RESTART_WAIT_MIN; no new merge starts meanwhile."""
        now = time.monotonic()
        self._restart_since = self._restart_since or now
        waits = any(getattr(e, "merges_under_test", bool)() for e in self.engines.values()) and now - self._restart_since < RESTART_WAIT_MIN * 60
        for e in self.engines.values():
            e.restart_pending = waits
        if not waits:
            self._restart_since = None
        return waits

    def maybe_restart(self) -> None:
        """koi merged a change to its own code: update the install (if install.sh made it), restart if the new
        code imports and still loads every running project (read-only smoke test)."""
        updated = [e for e in self.engines.values() if e.self_updated]
        for e in self.engines.values():
            e.self_updated = False
        any_engine = next(iter(self.engines.values()))
        head = self._checkout_head(updated)
        if head is not None and head == self._smoke_failed_head:
            return  # this update already failed the smoke test and the human was told; wait for a new one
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
        ok, reason = self.smoke_check()
        if not ok:
            self._smoke_failed_head = head
            any_engine.notify("koi merged an update to itself, but the new code failed the smoke test against "
                              "~/.koi, so koi keeps running the old version (no restart). Fix it with a new merge, "
                              f"or restart koi by hand once the data is ready.\n{reason[-1200:]}", kind="error")
            return
        self._smoke_failed_head = None
        any_engine.notify("koi updated itself and is restarting.", kind="self_update", short=push_text.updated())
        for e in self.engines.values():
            getattr(e, "schedule_health_scan", lambda: None)()  # recheck runtime parity once koi up has restarted the dashboard
        self.restart_requested = True
