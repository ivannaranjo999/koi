"""`koi doctor` checks for the AI tools a project uses: binary, login and run cap. Never prints secrets.

`check_claude_cli` and `check_credentials` are Claude's own and return nothing when the project does not use Claude;
`check_tools` covers every other tool. `koi.doctor` is imported inside functions because it imports this module."""

from __future__ import annotations

import functools
import os
import shutil
import signal
import subprocess
import tempfile
from typing import TYPE_CHECKING

from koi import budget, image_tools, paths, project_image, project_tools, tool_versions
from koi.config import Config
from koi.config_secrets import SECRET_NAMES
from koi.executors import credentials

if TYPE_CHECKING:
    from koi.doctor import Check


def tools_in_use(cfg: Config) -> dict[str, list[str]]:
    """Executors this project can run -> where they are used (`project`, `stage <id>`, `fallback`)."""
    from koi import executors
    use: dict[str, list[str]] = {}
    if cfg.tool != executors.DEFAULT or any(not s.tool for s in cfg.workflow.stages if not s.waits_for_person):
        use.setdefault(cfg.tool, []).append("project")
    for s in cfg.workflow.stages:
        if s.tool:
            use.setdefault(s.tool, []).append(f"stage {s.id}")
    if cfg.fallback_tool:
        use.setdefault(cfg.fallback_tool, []).append("fallback")
    return use


def check_claude_cli(cfg: Config) -> list[Check]:
    """Local runner: `claude` is on PATH. Nothing for a project that does not use Claude."""
    from koi import doctor, runner_doctor
    if not budget.uses_claude(cfg):
        return []
    found = shutil.which("claude")
    ver = runner_doctor._claude_version(["claude", "--version"]) if found else None
    return [doctor.Check("claude CLI", bool(found),
                         ("found on PATH" + (f", {ver}" if ver else "")) if found else "not on PATH",
                         "install Claude Code (https://claude.com/claude-code) and make sure `claude` is on PATH",
                         tool="claude", need="cli")]


def check_credentials(cfg: Config) -> list[Check]:
    """Claude's token or API key is set. Nothing for a project that does not use Claude."""
    from koi import doctor
    if not budget.uses_claude(cfg):
        return []
    (var,) = credentials.secret_env("claude", cfg.billing.mode)
    present = bool(cfg.secret(var))
    how = " (get it with `claude setup-token`)" if var == "CLAUDE_CODE_OAUTH_TOKEN" else ""
    return [doctor.Check(f"credentials ({var})", present, "set" if present else "missing",
                         f"add {var}=... to {paths.secrets_env()} (or {cfg.env_path} for this project only){how}",
                         tool="claude", need="login")]


def _image_label(image: str, key: str) -> str | None:
    from koi import agent_images
    try:
        return agent_images.image_label(image, functools.partial(subprocess.run, timeout=30), key=key) or None
    except (OSError, subprocess.SubprocessError):  # no docker or it hangs: the docker check reports that
        return None


def check_versions(cfg: Config) -> list[Check]:
    """The version of every agent CLI in the image and whether a newer one exists. Being behind is no
    warning: the weekly `tool_update` job handles it, and a failed update is an item in `koi get todo`."""
    from koi import doctor, runner_doctor
    out = []
    pinned = cfg.runner.tool_versions == "pinned" or image_tools.pinned(cfg.runner.image)
    for tool in image_tools.label_tools(_image_label(cfg.runner.image, "koi.tools")):
        binary = tool_versions.PACKAGES[tool].binary
        ver = runner_doctor._claude_version(["docker", "run", "--rm", "--entrypoint", binary, cfg.runner.image, "--version"], 60)
        detail = ver or "could not be read from the image"
        newest = tool_versions.newest(tool) if ver else None
        if newest and tool_versions.newer(newest, tool_versions.find(ver)):
            detail += f"; newer: {newest} " + ("(not installed: runner.tool_versions is pinned)" if pinned else
                                               "(koi updates weekly; now: `koi run job tool_update`)")
        elif newest:
            detail += "; newest"
        out.append(doctor.Check(f"{tool} version", ver is not None, detail, "rebuild with `koi run image`",
                                required=False))
    return out


def _build_fix(cfg: Config, tool: str, binary: str) -> str:
    """The image build command that adds `tool` and keeps every tool the image and the projects already need."""
    if tool not in image_tools.IMAGE_TOOLS:
        return f"add `{binary}` to the agent image (`koi run image`)"
    label = _image_label(cfg.runner.image, "koi.tools")
    wanted = {*image_tools.configured_tools(label), *image_tools.tools_for(cfg)}
    hint = image_tools.build_hint([t for t in image_tools.IMAGE_TOOLS if t in wanted])
    return f"add `{binary}` to the agent image: `{hint}`"


def _install_fix(binary: str) -> str:
    npm = next((p.npm for p in tool_versions.PACKAGES.values() if p.binary == binary), None)
    return f"install `{binary}`" + (f" (`npm install -g {npm}`)" if npm else "") + " and put it on PATH"


def _image_ready(cfg: Config) -> bool:
    """Docker answers and has the agent image; if not, `check_runner` already reports it as a failed check."""
    from koi import doctor
    r = doctor._run(["docker", "image", "inspect", cfg.runner.image])
    return r is not None and r.returncode == 0


def _check_binary(cfg: Config, tool: str, binary: str, used_by: str, required: bool) -> Check:
    from koi import doctor
    name = f"{tool} binary `{binary}`"
    if cfg.runner.kind == "local":
        found = bool(shutil.which(binary))
        where = "on PATH"
    else:
        r = doctor._run(["docker", "run", "--rm", "--entrypoint", "sh", cfg.runner.image, "-c",
                         f"command -v {binary}"], 60)
        if r is None or r.returncode == 125:  # docker's own failure says nothing about the tool
            return doctor.Check(name, False, f"not checked: the test container did not run; needed by {used_by}",
                                "fix the docker and container checks first", required=False)
        found = r.returncode == 0
        where = f"in image {cfg.runner.image}"
    fix = ""
    if not found:
        fix = (_install_fix(binary) if cfg.runner.kind == "local"
               else _build_fix(cfg, tool, binary))
    return doctor.Check(name, found, where if found else f"not found {where}; needed by {used_by}", fix,
                        required=required, tool=tool, need="cli")


def _check_login(cfg: Config, tool: str, env: tuple[str, ...], used_by: str, required: bool) -> list[Check]:
    """A tool with its own login (codex, copilot, gemini) gets one check: secret or login file. Others: one per variable."""
    from koi import doctor
    where_to_add = f"{paths.secrets_env()} (or {cfg.env_path})"
    names = credentials.secret_env(tool, cfg.billing.mode)
    if not names:
        out = []
        for var in env:
            present = bool(cfg.secret(var))
            out.append(doctor.Check(f"{tool} credential {var}", present,
                                    "set" if present else f"missing; needed by {used_by}",
                                    f"add {var}=... to {where_to_add}",
                                    required=required, tool=tool, need="login"))
        return out
    present = credentials.has_credential(tool, cfg)
    if present:
        source = next((n for n in names if cfg.secret(n)), f"{tool} auth file")
        detail = f"set ({source})"
    else:
        detail = f"missing; needed by {used_by}"
    fix = credentials.login_steps(tool, cfg.billing.mode, where_to_add)
    return [doctor.Check(f"{tool} credential", present, detail, fix, required=required, tool=tool, need="login")]


def check_tools(cfg: Config) -> list[Check]:
    """For each non-Claude executor in use: its binary, login (never values) and billing.
    A missing binary or login fails the doctor for the project's own tool; for a tool that only a stage or the
    fallback uses it is a warning. Every problem says where the tool is used."""
    from koi import doctor, executors
    image_ready: bool | None = None  # asked once, and only when a tool needs it
    out: list[Check] = []
    for tool, where in sorted(tools_in_use(cfg).items()):
        if tool == executors.DEFAULT:
            continue
        used_by = ", ".join(where)
        try:
            needs = executors.get(tool).needs
        except executors.UnknownExecutorError as e:
            out.append(doctor.Check(f"tool {tool}", False, f"{e} (used by {used_by})",
                                    "pick a known tool in koi.yaml or the workflow", required=False))
            continue
        label = f"tool {tool} ({used_by})"
        if tool == "command":  # a shell command, no binary or credentials of its own
            out.append(doctor.Check(label, True, "billing none", required=False))
            continue
        out.append(doctor.Check(label, True, f"billing {needs.billing}", required=False))
        required = "project" in where
        if cfg.runner.kind != "local" and image_ready is None:
            image_ready = _image_ready(cfg)
        if cfg.runner.kind == "local" or image_ready:
            out.append(_check_binary(cfg, tool, needs.binary, used_by, required))
        out.extend(_check_login(cfg, tool, needs.env, used_by, required))
        lim = (cfg.tool_limits.get(tool) or {}).get("runs_per_day")
        if needs.billing != "none" and lim is None:
            out.append(doctor.Check(f"{tool} run cap", False,
                                    "no tool_limits runs_per_day: " + (
                                        "usage is only capped by the $ budget" if needs.billing == "api"
                                        else "nothing in koi caps how much of your plan its runs use"),
                                    f"optional: set `tool_limits: {{{tool}: {{runs_per_day: 20}}}}` in {cfg.config_path}",
                                    required=False))
    return out


def check_project_tools(cfg: Config) -> list[Check]:
    """Local runner: which declared project tools fail their check on this machine. koi installs nothing here. Only a
    person's `koi doctor` runs the checks, never the health scan: they are commands from the project's file."""
    from koi import doctor
    if cfg.runner.kind != "local":
        return []
    out = []
    for tool in cfg.project_tools:
        why = _failing(tool.check, tool.secrets)
        out.append(doctor.Check(f"project tool {tool.name}", not why,
                                f"`{project_tools.shown(tool.check)}` {why or 'works'}",
                                f"install {tool.name} on this machine (koi installs nothing here)", required=False))
    return out


def _failing(command: str, secrets: tuple[str, ...]) -> str:
    """Why `command` does not succeed; "" when it does. Without secrets and with an empty HOME, as agents run."""
    env = {k: v for k, v in os.environ.items() if k not in SECRET_NAMES and k not in secrets}
    with tempfile.TemporaryDirectory() as home:
        try:
            p = subprocess.Popen(["sh", "-c", command], cwd=home, env={**env, "HOME": home}, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        except OSError as e:
            return f"could not be run ({e.strerror})"
        try:
            code = p.wait(timeout=project_image.CHECK_SECONDS)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)
            p.wait()
            return f"takes longer than {project_image.CHECK_SECONDS} seconds"
    return f"fails (exit code {code})" if code else ""
