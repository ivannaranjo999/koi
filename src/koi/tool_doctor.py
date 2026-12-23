"""`koi doctor` checks for the non-Claude tools a project uses: binary, login and run cap. Never prints secrets.

Claude has its own checks in `koi.doctor`, which re-exports `tools_in_use` and `check_tools`; `doctor` is imported
inside functions because it imports this module."""

from __future__ import annotations

import functools
import shutil
import subprocess
from typing import TYPE_CHECKING

from koi import image_tools, paths, tool_versions
from koi.config import Config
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


def _image_label(image: str, key: str) -> str | None:
    from koi import lifecycle
    try:
        return lifecycle.image_label(image, functools.partial(subprocess.run, timeout=30), key=key) or None
    except (OSError, subprocess.SubprocessError):  # no docker or it hangs: the docker check reports that
        return None


def check_versions(cfg: Config) -> list[Check]:
    """The version of every agent CLI in the image and whether a newer one exists (T-434). Being behind is no
    warning: the weekly `tool_update` job handles it, and a failed update is an item in `koi todo`."""
    from koi import doctor
    out = []
    pinned = cfg.runner.tool_versions == "pinned" or image_tools.pinned(cfg.runner.image)
    for tool in image_tools.label_tools(_image_label(cfg.runner.image, "koi.tools")):
        binary = tool_versions.PACKAGES[tool].binary
        ver = doctor._claude_version(["docker", "run", "--rm", "--entrypoint", binary, cfg.runner.image, "--version"], 60)
        detail = ver or "could not be read from the image"
        newest = tool_versions.newest(tool) if ver else None
        if newest and tool_versions.newer(newest, tool_versions.find(ver)):
            detail += f"; newer: {newest} " + ("(not installed: runner.tool_versions is pinned)" if pinned else
                                               "(koi updates weekly; now: `koi job run tool_update`)")
        elif newest:
            detail += "; newest"
        out.append(doctor.Check(f"{tool} version", ver is not None, detail, "rebuild with `koi system image build`",
                                required=False))
    return out


def _build_fix(cfg: Config, tool: str, binary: str) -> str:
    """The image build command that adds `tool` and keeps every tool the image and the projects already need."""
    if tool not in image_tools.IMAGE_TOOLS:
        return f"add `{binary}` to the agent image (`koi system image build`)"
    label = _image_label(cfg.runner.image, "koi.tools")
    wanted = {*image_tools.configured_tools(label), *image_tools.tools_for(cfg)}
    hint = image_tools.build_hint([t for t in image_tools.IMAGE_TOOLS if t in wanted])
    return f"add `{binary}` to the agent image: `{hint}`"


def _check_binary(cfg: Config, tool: str, binary: str, used_by: str) -> Check:
    from koi import doctor
    if cfg.runner.kind == "local":
        found = bool(shutil.which(binary))
        where = "on PATH"
    else:
        r = doctor._run(["docker", "run", "--rm", "--entrypoint", "sh", cfg.runner.image, "-c",
                         f"command -v {binary}"], 60)
        found = r is not None and r.returncode == 0
        where = f"in image {cfg.runner.image}"
    fix = ""
    if not found:
        fix = (f"install `{binary}` and put it on PATH" if cfg.runner.kind == "local"
               else _build_fix(cfg, tool, binary))
    return doctor.Check(f"{tool} binary `{binary}`", found,
                        where if found else f"not found {where}; needed by {used_by}", fix, required=False)


def _check_login(cfg: Config, tool: str, env: tuple[str, ...], used_by: str) -> list[Check]:
    """A tool with its own login (codex) gets one check: secret or login file. Others: one per variable."""
    from koi import doctor
    where_to_add = f"{paths.secrets_env()} (or {cfg.env_path})"
    names = credentials.secret_env(tool, cfg.billing.mode)
    if not names:
        out = []
        for var in env:
            present = bool(cfg.secret(var))
            out.append(doctor.Check(f"{tool} credential {var}", present,
                                    "set" if present else f"missing; needed by {used_by}",
                                    f"add {var}=... to {where_to_add}", required=False))
        return out
    present = credentials.has_credential(tool, cfg)
    if present:
        source = next((n for n in names if cfg.secret(n)), f"{tool} auth file")
        detail = f"set ({source})"
    else:
        detail = f"missing; needed by {used_by}"
    fix = f"run `{tool} login` on this machine or add " + " / ".join(f"{n}=..." for n in names) + f" to {where_to_add}"
    return [doctor.Check(f"{tool} credential", present, detail, fix, required=False)]


def check_tools(cfg: Config) -> list[Check]:
    """For each non-Claude executor in use: its binary, login (never values) and billing.
    Problems are warnings that say where the tool is used."""
    from koi import doctor, executors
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
        out.append(_check_binary(cfg, tool, needs.binary, used_by))
        out.extend(_check_login(cfg, tool, needs.env, used_by))
        lim = (cfg.tool_limits.get(tool) or {}).get("runs_per_day")
        if needs.billing == "api" and lim is None:
            out.append(doctor.Check(f"{tool} run cap", False,
                                    "no tool_limits runs_per_day: usage is only capped by the $ budget",
                                    f"optional: set `tool_limits: {{{tool}: {{runs_per_day: 20}}}}` in {cfg.config_path}",
                                    required=False))
    return out
