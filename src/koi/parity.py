"""Runtime parity (T-357): every place koi itself runs must be on the same code. No AI, never raises.

The reference is this process (`koi doctor`, the CLI on the host). It is compared with the running
supervisor (`code_hash` in state.json) and the koi-dash container (its `koi.code` label). A part that is
not running is skipped, not a failure. The agent image and the check container are separate doctor checks.
"""
from __future__ import annotations

import json

from koi import __version__, paths


def safe_code_hash() -> str | None:
    """`dashboard.code_hash()`, or None when it cannot be computed (then parity compares versions only)."""
    try:
        from koi import dashboard
        return dashboard.code_hash() or None
    except Exception:  # noqa: BLE001
        return None


def _supervisor_part(ref_hash: str) -> tuple[str, bool]:
    """(text, ok) for the running supervisor; a named skip when it is not running or unreadable."""
    try:
        from koi import cli
        data = json.loads(paths.state_json().read_text())
        sup = data.get("supervisor") or {}
        if not sup.get("running") or not cli._pid_alive():
            return "supervisor skipped (not running)", True
        ver, code = data.get("version"), data.get("code_hash") or None  # old state.json: no code_hash, version only
        same = ver == __version__ and (code is None or code == ref_hash)
        text = f"supervisor {ver}/{(code or 'n/a')[:8]}"
        return (text if not same else "supervisor ok"), same
    except Exception:  # noqa: BLE001
        return "supervisor skipped (no state)", True


def _dash_part(ref_hash: str) -> tuple[str, bool]:
    try:
        from koi import dashboard
        info = dashboard.container_info()
        if info is None:
            return "dashboard skipped (no running container)", True
        return ("dashboard ok", True) if info[0] == ref_hash else (f"dashboard {info[0][:8]}", False)
    except Exception:  # noqa: BLE001
        return "dashboard skipped (unreadable)", True


def runtime_checks(cfg=None) -> list:
    """One `runtime parity` check (a warning): ok, or the mismatching runtimes with the fix."""
    from koi.doctor import Check
    try:
        from koi import dashboard
        ref = dashboard.code_hash()
        parts = [_supervisor_part(ref), _dash_part(ref)]
        shown = [t for t, _ in parts if t]
        if all(ok for _, ok in parts):
            return [Check("runtime parity", True, ", ".join(shown), required=False)]
        bad = [t for t, ok in parts if not ok]
        detail = f"{'; '.join(bad)} != cli {__version__}/{ref[:8]}"
        ok_parts = [t for t, ok in parts if ok and t]
        if ok_parts:
            detail += "; " + ", ".join(ok_parts)
        return [Check("runtime parity", False, detail,
                      "restart koi (`koi down && koi up`) and rebuild the dashboard (`koi dash`); also see the "
                      "`agent image current` and `check command` checks", required=False)]
    except Exception as e:  # noqa: BLE001
        return [Check("runtime parity", True, f"skipped ({type(e).__name__})", required=False)]
