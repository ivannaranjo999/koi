"""Start koi at login: a systemd user unit that runs `koi up` (Linux only)."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from koi.things import output

UNIT_NAME = "koi.service"


def unit_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "systemd" / "user" / UNIT_NAME


def _quote(value: str) -> str:
    """Quote one systemd word: `%` is a specifier, quotes and backslashes need escaping."""
    value = value.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
    return f'"{value}"' if any(c in value for c in " \t'") else value


def render_unit(python: str | None = None, path: str | None = None, koi_home: str | None = None) -> str:
    """Unit text. Only PATH and KOI_HOME are written; secrets stay in ~/.koi/config/*.env."""
    python = python or sys.executable
    path = os.environ.get("PATH", "") if path is None else path
    koi_home = os.environ.get("KOI_HOME") if koi_home is None else koi_home
    env = [f"PATH={path}"] + ([f"KOI_HOME={koi_home}"] if koi_home else [])
    lines = [
        "[Unit]",
        "Description=koi (software team of AI coding agents)",
        "After=network-online.target",
        "",
        "[Service]",
        "Type=simple",
        f"ExecStart={_quote(python)} -m koi up",
        *[f"Environment={_quote(e)}" for e in env],
        "Restart=on-failure",
        "RestartSec=30",
        "",
        "[Install]",
        "WantedBy=default.target",
        "",
    ]
    return "\n".join(lines)


def _systemctl(*args: str, run=subprocess.run):
    return run(["systemctl", "--user", *args], capture_output=True, text=True)


def _unsupported() -> str | None:
    if not sys.platform.startswith("linux"):
        return "starting koi at login needs Linux with systemd; this platform is not supported."
    if not shutil.which("systemctl"):
        return "systemctl not found: starting koi at login needs systemd."
    return None


def install(start: bool = True, run=subprocess.run, running_pid: int | None = None) -> int:
    err = _unsupported()
    if err:
        print(err, file=sys.stderr)
        return 1
    p = unit_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(render_unit())
    print(f"wrote {p}")
    _systemctl("daemon-reload", run=run)
    # If the unit is already running, its own pid is in koi's pid file: that is not a manual `koi up`.
    active = (_systemctl("is-active", UNIT_NAME, run=run).stdout or "").strip() == "active"
    if start and running_pid and not active:
        print(f"koi is already running by hand (pid {running_pid}): enabled, not started. "
              "Run `koi down`, then `systemctl --user start koi`.")
        start = False
    r = _systemctl("enable", *(["--now"] if start and not active else []), UNIT_NAME, run=run)
    if r.returncode != 0:
        print(f"systemctl enable failed: {(r.stderr or '').strip()}", file=sys.stderr)
        return 1
    if active and start:
        # `enable --now` leaves an active unit alone; restart so the new unit (PATH etc.) applies.
        r = _systemctl("restart", UNIT_NAME, run=run)
        if r.returncode != 0:
            print(f"systemctl restart failed: {(r.stderr or '').strip()}", file=sys.stderr)
            return 1
        print("koi will start at login and was restarted with the new unit.")
    elif active:
        print("koi will start at login. It is running with the old unit: "
              "`systemctl --user restart koi` applies the change.")
    else:
        print("koi will start at login" + (" and is starting now." if start else "."))
    print("Tip: `loginctl enable-linger $USER` starts it at boot without logging in. "
          "Logs: `journalctl --user -u koi -n 50`. Run `koi create service` again if PATH or tools change.")
    return 0


def uninstall(run=subprocess.run) -> int:
    err = _unsupported()
    if err:
        print(err, file=sys.stderr)
        return 1
    p = unit_path()
    if not p.exists():
        print("The login service is not installed.")
        return 0
    _systemctl("disable", "--now", UNIT_NAME, run=run)
    p.unlink(missing_ok=True)
    _systemctl("daemon-reload", run=run)
    print(f"removed {p}")
    return 0


def state(run=subprocess.run) -> dict:
    """What systemd says about the unit; `enabled` and `active` are None when it is not installed."""
    p = unit_path()
    if not p.exists():
        return {"installed": False, "unit": str(p), "enabled": None, "active": None}
    enabled, active = ((_systemctl(q, UNIT_NAME, run=run).stdout or "").strip() or "unknown" for q in ("is-enabled", "is-active"))
    return {"installed": True, "unit": str(p), "enabled": enabled, "active": active}


def status(fmt: str | None = None, run=subprocess.run) -> int:
    """`fmt`: print the state as json or yaml. 1 when the service does not run."""
    err = _unsupported()
    if err:
        print(err, file=sys.stderr)
        return 1
    now = state(run)
    if fmt:
        output.show(fmt, now)
    elif not now["installed"]:
        print("login service: not installed (`koi create service`)")
    else:
        print(f"login service: installed ({now['unit']})\n  enabled: {now['enabled']}\n  active:  {now['active']}\n"
              "  logs:    journalctl --user -u koi -n 50")
    return 0 if now["active"] == "active" else 1
