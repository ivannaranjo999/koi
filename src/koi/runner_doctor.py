"""`koi doctor` checks for where runs happen: the runner (Docker, agent image), the parity runner and the CI commands.

`koi.doctor` re-exports them; it is imported inside functions because it imports this module."""

from __future__ import annotations

import os
import secrets
import shutil
import sys
from typing import TYPE_CHECKING

from koi.config import Config

if TYPE_CHECKING:
    from koi.doctor import Check


def _claude_version(cmd: list[str], timeout: int = 20) -> str | None:
    from koi import doctor
    proc = doctor._run(cmd, timeout)
    if proc is None or proc.returncode != 0 or not proc.stdout.strip():
        return None
    return proc.stdout.strip().splitlines()[0]


def check_runner(cfg: Config) -> list[Check]:
    from koi.doctor import Check
    from koi import doctor
    if cfg.runner.kind == "local":
        return doctor.check_claude_cli(cfg)
    proc = doctor._run(["docker", "info"])
    if proc is None or proc.returncode != 0:
        return [Check("docker", False, "not reachable", "install/start Docker and make sure your user can run `docker info`")]
    out = [Check("docker", True, "reachable")]
    img = doctor._run(["docker", "image", "inspect", cfg.runner.image])
    ok = img is not None and img.returncode == 0
    out.append(Check("agent image", ok, cfg.runner.image if ok else f"{cfg.runner.image} not found", "run `koi system image build`"))
    if ok:
        from koi import lifecycle
        st = lifecycle.image_state(cfg.runner.image)
        current = not st["stale"] and not st.get("label_missing")
        detail = "matches the code" if current else (lifecycle.STALE_IMAGE_TEXT if st["stale"] else lifecycle.STALE_LABEL_TEXT)
        from koi import runner_health
        started, why = runner_health.probe(cfg.runner.image)
        problem = None if started else runner_health.classify(why)
        fix = "" if started else (runner_health.hint_for(problem) if problem
                                  else f"check `docker run --rm {cfg.runner.image} true`")
        out.append(Check("container start", started, "a test container starts" if started else why, fix))
        if sys.platform.startswith("linux"):
            km = runner_health.kernel_mismatch()
            out.append(Check("kernel modules", km is None, km or "match the running kernel", "reboot the machine",
                             required=False))
        out.append(Check("agent image current", current, detail, "run `koi system image build`", required=False))
        out += doctor.check_versions(cfg)
        shot = doctor._claude_version(["docker", "run", "--rm", "--entrypoint", "koi-shot", cfg.runner.image, "--version"], 60)
        out.append(Check("browser", shot is not None, shot or "koi-shot (headless Chromium) is not in the image",
                         "run `koi system image build` (without --no-browser)", required=False))
    return out


def _runtime_binary(name: str, ver: str) -> str:
    return {"python": f"python{ver}", "node": "node", "go": "go"}.get(name, name)


def smoke_check_command(cfg: Config, runner=None) -> tuple[bool, str]:
    """Start the CI parity runner (`koi ci-check --help`) where koi runs the check: the agent container in docker mode
    (same mount and PYTHONPATH as the real check), the host in local mode. `(ok, reason)`; never raises (T-305)."""
    try:
        if runner is None:
            from koi import runners
            runner = runners.make(cfg)
        code, out = runner.run_command(cfg.repo, "koi ci-check --help", 60, name=f"doctor-smoke-{os.getpid()}-{secrets.token_hex(3)}")  # unique: overlapping smokes must not collide
    except Exception as e:  # noqa: BLE001
        return False, f"{type(e).__name__}: {e}"[:200]
    if code == 0:
        return True, ""
    tail = " ".join((out or "").split())[-160:]
    return False, f"exit {code}" + (f": {tail}" if tail else "")


def check_ci(cfg: Config) -> list[Check]:
    """Informational: the verify and check commands with their source, and the CI runtime versions."""
    from koi.doctor import Check
    from koi import doctor
    from koi.ci import detect_ci
    from koi.detect import detect
    try:
        info = detect_ci(cfg.repo)
        det = detect(cfg.repo)
    except Exception:  # noqa: BLE001
        return []
    out = []
    g = cfg.git
    if g.verify_command:
        out.append(Check("verify command", True, f"{g.verify_command} (setting commands.verify)", required=False))
    elif det.verify_command:
        out.append(Check("verify command", True, f"{det.verify_command} (detected {det.verify_source})", required=False))
    cmd, src = ((g.check_command, "setting commands.check") if g.check_command
                else (det.check_command, f"detected: {det.check_source}") if det.check_command else ("", ""))
    if cmd:
        if cmd.split()[:2] == ["koi", "ci-check"]:
            ok, why = doctor.smoke_check_command(cfg)
            out.append(Check("check command", ok, f"{cmd} ({src})" + ("" if ok else f"; cannot start: {why}"),
                             "" if ok else "run `koi system image build` (docker) or reinstall koi so `python3 -m koi.ci_parity` "
                             "starts where koi runs the check", required=False))
        else:
            out.append(Check("check command", True, f"{cmd} ({src})", required=False))
    if not info.found:
        out.append(Check("ci", False, f"no CI test command found ({info.source})", required=False))
    for name, vers in info.runtimes.items():
        out.append(Check(f"ci {name}", True, "CI covers " + ", ".join(vers), required=False))
        if cfg.runner.kind == "docker":  # the full check runs in the agent container: look there, not on the host
            out += doctor._ci_runtimes_in_image(cfg, name, vers)
            continue
        missing = [v for v in vers if not shutil.which(_runtime_binary(name, v))]
        if name != "python" and vers:
            missing = [] if shutil.which(name) else vers
        if missing and name == "python" and shutil.which("uv"):
            out.append(Check(f"ci {name} installed", True, f"{', '.join(missing)} via uv (fetched on first use)",
                             required=False))
        elif missing:
            out.append(Check(f"ci {name} installed", False, "not installed: " + ", ".join(missing),
                             f"install {name} {', '.join(missing)} to reproduce CI locally", required=False))
    return out


def _ci_runtimes_in_image(cfg: Config, name: str, vers: list[str], runner=None) -> list[Check]:
    """CI runtime versions inside the agent image, where `koi ci-check` runs with the docker runner. A python the
    image lacks is fine when the image has uv (ci_parity fetches it). Never raises; no check when docker is down."""
    from koi.doctor import Check
    bins = [_runtime_binary(name, v) for v in vers]
    probe = "; ".join(f"command -v {b} >/dev/null 2>&1 && echo have:{b}" for b in dict.fromkeys(bins))
    probe += "; command -v uv >/dev/null 2>&1 && echo have:uv; true"
    try:
        if runner is None:
            from koi import runners
            runner = runners.make(cfg)
        code, text = runner.run_command(cfg.repo, probe, 60,
                                        name=f"doctor-ci-{os.getpid()}-{secrets.token_hex(3)}")
    except Exception:  # noqa: BLE001
        return []
    if code != 0:
        return []
    have = {ln.split(":", 1)[1].strip() for ln in (text or "").splitlines() if ln.startswith("have:")}
    missing = [v for v, b in zip(vers, bins) if b not in have]
    if not missing:
        return [Check(f"ci {name} installed", True, "in the agent image", required=False)]
    if name == "python" and "uv" in have:
        return [Check(f"ci {name} installed", True, f"{', '.join(missing)} via uv in the agent image "
                      "(fetched on first use)", required=False)]
    return [Check(f"ci {name} installed", False, f"not in the agent image: {', '.join(missing)}",
                  f"add {name} {', '.join(missing)} to the agent image (runner.image) so koi ci-check can run them",
                  required=False)]
