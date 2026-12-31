"""`koi doctor` checks for where runs happen: the runner (Docker, agent image), the parity runner and the CI commands.

`koi.doctor` is imported inside functions because it imports this module."""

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
    from koi import doctor, tool_doctor
    if cfg.runner.kind == "local":
        return tool_doctor.check_claude_cli(cfg)
    proc = doctor._run(["docker", "info"])
    if proc is None or proc.returncode != 0:
        return [Check("docker", False, "not reachable", "install/start Docker and make sure your user can run `docker info`")]
    out = [Check("docker", True, "reachable")]
    img = doctor._run(["docker", "image", "inspect", cfg.runner.image])
    ok = img is not None and img.returncode == 0
    out.append(Check("agent image", ok, cfg.runner.image if ok else f"{cfg.runner.image} not found", "run `koi run image`"))
    if ok:
        from koi import agent_images
        st = agent_images.image_state(cfg.runner.image)
        current = not st["stale"] and not st.get("label_missing")
        detail = "matches the code" if current else (agent_images.STALE_IMAGE_TEXT if st["stale"] else agent_images.STALE_LABEL_TEXT)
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
        out.append(Check("agent image current", current, detail, "run `koi run image`", required=False))
        out += tool_doctor.check_versions(cfg)
        shot = _claude_version(["docker", "run", "--rm", "--entrypoint", "koi-shot", cfg.runner.image, "--version"], 60)
        out.append(Check("browser", shot is not None, shot or "koi-shot (headless Chromium) is not in the image",
                         "run `koi run image` (without --no-browser)", required=False))
    return out


def _runtime_binary(name: str, ver: str) -> str:
    return {"python": f"python{ver}", "node": "node", "go": "go"}.get(name, name)


def check_ci(cfg: Config) -> list[Check]:
    """Informational: the verify command with its source, and the CI runtime versions."""
    from koi.doctor import Check
    from koi.ci import detect_ci
    from koi.detect import detect
    try:
        info = detect_ci(cfg.repo)
        det = detect(cfg.repo)
    except Exception:  # noqa: BLE001
        return []
    out = []
    if cfg.commands.verify:
        out.append(Check("verify command", True, f"{cfg.commands.verify} (setting commands.verify)", required=False))
    elif det.verify_command:
        out.append(Check("verify command", True, f"{det.verify_command} (detected {det.verify_source})", required=False))
    out += _check_old_failures(cfg, cfg.commands.verify or det.verify_command)
    if not info.found:
        out.append(Check("ci", False, f"no CI test command found ({info.source})", required=False))
    for name, vers in info.runtimes.items():
        out.append(Check(f"ci {name}", True, "CI covers " + ", ".join(vers), required=False))
        if cfg.runner.kind == "docker":  # `koi run ci-check` as the verify command runs in the agent container: look there
            out += _ci_runtimes_in_image(cfg, name, vers)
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


def _check_old_failures(cfg: Config, command: str | None) -> list[Check]:
    """An existing project: do its tests fail already, or does the command not even start? Runs nothing: it reads what
    the last merge, release or sweep found (`koi.old_failures`)."""
    from koi import old_failures, project_kind
    from koi.doctor import Check
    from koi.store import Store
    if not command or not project_kind.small(cfg) or not cfg.db_path.exists():
        return []
    store, branch = Store(cfg.db_path), cfg.git.work_branch
    if found := old_failures.last(store.get(old_failures.not_run_key(branch)), command):
        return [Check("test command", False, old_failures.cannot_start(found[1], found[0], branch),
                      "install what the command needs where koi runs the tests, or correct `commands.verify`",
                      required=False)]
    found = old_failures.last(store.get(old_failures.key(branch)), command)
    if not found or not found[1].code:
        return []
    return [Check("old failures", True, old_failures.doctor_line(found[1], found[0], branch), required=False)]


def _ci_runtimes_in_image(cfg: Config, name: str, vers: list[str], runner=None) -> list[Check]:
    """CI runtime versions inside the agent image, where `koi run ci-check` runs with the docker runner. A python the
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
                  f"add {name} {', '.join(missing)} to the agent image (runner.image) so koi run ci-check can run them",
                  required=False)]
