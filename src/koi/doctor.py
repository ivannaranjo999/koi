"""`koi doctor`: check a project's setup and say exactly what to fix. Never prints secret values."""

from __future__ import annotations

import shutil  # noqa: F401 - tests patch doctor.shutil
import stat
import sys  # noqa: F401 - tests patch doctor.sys
import json
import subprocess
from dataclasses import dataclass

import yaml

from koi import budget, codesize, gitops, paths, usage
from koi import config as config_mod
from koi.config import Config
from koi.mcp_doctor import check_mcp  # noqa: F401 - re-exported
from koi.project_doctor import (check_brain_pending, check_dashboard_lan, check_issues, check_layout,  # noqa: F401 - re-exported
                                check_routines, check_routing, check_tickets)
from koi.runner_doctor import (_ci_runtimes_in_image, _claude_version, _runtime_binary, check_ci,  # noqa: F401 - re-exported
                               check_runner)
from koi.skills_doctor import _SKILL_LINK, _skill_problems, check_skill_use, check_skills  # noqa: F401 - re-exported
from koi.tool_doctor import (check_claude_cli, check_credentials, check_tools, check_versions,  # noqa: F401 - re-exported
                             tools_in_use)


@dataclass
class Check:
    name: str
    ok: bool
    detail: str = ""
    fix: str = ""
    required: bool = True
    tool: str = ""  # the AI tool this check is about; with `need` it makes a NEXT STEPS entry (koi.wizard)
    need: str = ""  # what the tool misses when not ok: cli | login | server | other (`fix` is the step)

    @property
    def status(self) -> str:
        """ok, warn (optional check failed) or fail (required check failed)."""
        return "ok" if self.ok else "fail" if self.required else "warn"

    def line(self) -> str:
        """`fail  name: detail` plus an indented `fix:` line (the setup wizard prints checks one by one)."""
        text = f"{self.status:<4}  {self.name}" + (f": {self.detail}" if self.detail else "")
        return text + (f"\n      fix: {self.fix}" if self.fix and not self.ok else "")


def table(checks: list[Check], show_all: bool = False) -> str:
    """Problems first with their fix, passed checks on one line (`views/doctor.py`)."""
    from koi.views import doctor as view

    return view.render(checks, show_all)


def _run(cmd: list[str], timeout: int = 20) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None


def check_repo(cfg: Config) -> list[Check]:
    repo = cfg.repo
    if not repo.is_dir():
        return [Check("repo", False, f"{repo} does not exist", f"fix `repo:` in {cfg.config_path}")]
    if not (repo / ".git").exists():
        return [Check("repo", False, f"{repo} is not a git repository", f"run `git init` in {repo} or fix `repo:` in {cfg.config_path}")]
    out = [Check("repo", True, str(repo))]
    branch, remote = cfg.git.release_branch, cfg.git.remote
    has_branch = gitops.ref_exists(repo, f"refs/heads/{branch}") or gitops.ref_exists(repo, f"refs/remotes/{remote}/{branch}")
    out.append(Check("base branch", has_branch, branch if has_branch else f"{branch!r} not found",
                     f"make a first commit on {branch!r} or set `git.release_branch` in {cfg.config_path}"))
    try:
        remotes = subprocess.run(["git", "remote"], cwd=repo, capture_output=True, text=True, timeout=20).stdout.split()
    except (OSError, subprocess.SubprocessError):
        remotes = []
    has_remote = remote in remotes
    out.append(Check("remote", has_remote, remote if has_remote else f"remote {remote!r} not found",
                     f"`git remote add {remote} <url>`, or set `git.push: false` in {cfg.config_path}", required=False))
    return out


def check_env_perms(cfg: Config) -> list[Check]:
    """Each secrets file that exists (shared secrets.env, the project's <n>.env) must be mode 600."""
    out = []
    for env_file in (paths.secrets_env(), cfg.env_path):
        if not env_file.exists():
            continue
        mode = stat.S_IMODE(env_file.stat().st_mode)
        out.append(Check(f"{env_file.name} permissions", mode == 0o600, f"{mode:o}", f"run `chmod 600 {env_file}`"))
    return out or [Check("secrets permissions", True, "no secrets files", required=False)]


def check_usage(cfg: Config) -> list[Check]:
    """Tell apart: the CLI failed, the `/usage` text is not understood, a reset time is unknown.

    The last two are not blocking (`required=False`): koi still runs, and pacing takes the safe lane.
    """
    if cfg.billing.mode != "subscription" or not budget.uses_claude(cfg):
        return []
    text = usage.fetch_raw()
    if text is None:
        return [Check("subscription usage", False, "`claude -p \"/usage\"` could not be read",
                      "make sure `claude` is installed and logged in with your subscription (`claude /login`)")]
    u = usage.parse(text)
    if u is None:
        return [Check("subscription usage format", False, "usage format not understood",
                      "run `koi usage --full` and report the format", required=False)]
    unknown = [name for name, w in _labelled_windows(u) if w.untimed]
    if unknown:
        return [Check("subscription usage reset", False,
                      f"reset time unknown for {', '.join(unknown)}: pacing runs on the safe lane",
                      "run `koi usage --full` and report the reset format", required=False)]
    return [Check("subscription usage", True, u.summary())]


def _labelled_windows(u: usage.Usage) -> list[tuple[str, usage.Window]]:
    out: list[tuple[str, usage.Window]] = []
    if u.session:
        out.append(("session", u.session))
    for i, w in enumerate(u.weeks, 1):
        out.append((f"week {i}" if len(u.weeks) > 1 else "week", w))
    return out


def check_telegram(cfg: Config) -> list[Check]:
    has_token = bool(cfg.secret("TELEGRAM_BOT_TOKEN"))
    if has_token and cfg.telegram.chat_ids:
        return [Check("telegram", True, "configured", required=False)]
    if not has_token and not cfg.telegram.chat_ids:  # optional and not wanted: nothing to fix, no alert
        return [Check("telegram", True, "not used (optional)", required=False)]
    missing = []
    if not has_token:
        missing.append(f"TELEGRAM_BOT_TOKEN in {paths.secrets_env()}")
    if not cfg.telegram.chat_ids:
        missing.append(f"`telegram.chat_ids` in {cfg.config_path}")
    return [Check("telegram", False, "half configured", "set " + " and ".join(missing), required=False)]


def check_sweep_lane(cfg: Config) -> list[Check]:
    """Informational: value and source of sweep.enabled and lane.solo."""
    try:
        pp = paths.project_config(cfg.name)
        if pp.exists():
            gdef, raw = config_mod.layers(cfg.name)
        else:
            gdef, raw = config_mod._global_defaults(yaml.safe_load(paths.global_config().read_text())
                                                    if paths.global_config().exists() else None), {}
    except Exception:
        gdef, raw = {}, {}
    out = []
    for sect, key, val in (("sweep", "enabled", cfg.sweep.enabled), ("lane", "solo", cfg.lane.solo)):
        def has(d):
            return isinstance(d.get(sect), dict) and key in d[sect]
        src = ("project koi.yaml" if has(raw) else
               "machine-wide defaults (config/koi.yaml)" if has(gdef) else "built-in default")
        out.append(Check(f"{sect}.{key}", True, f"{str(bool(val)).lower()} ({src})", required=False))
    return out


def run_checks(cfg: Config) -> list[Check]:
    checks: list[Check] = []
    for fn in (check_repo, check_runner, check_mcp, check_credentials, check_env_perms, check_usage, check_tools, check_telegram, check_layout, check_tickets, check_routing, check_dashboard_lan, check_brain_pending, check_skills, check_sweep_lane, check_ci, check_routines, check_issues, codesize.doctor_check):
        checks.extend(fn(cfg))
    from koi import deploy_doctor, friction_doctor, gate_doctor, home_backup, home_cleanup, knowledge_doctor, local_probe, mounts_doctor, parity, remote_data_doctor, run_folders
    checks.extend(local_probe.checks(cfg) + parity.runtime_checks(cfg) + mounts_doctor.check_mounts(cfg) + knowledge_doctor.check_knowledge(cfg) + remote_data_doctor.check_remote_data(cfg) + friction_doctor.check_friction(cfg) + deploy_doctor.check_deploy(cfg) + gate_doctor.check_gates(cfg) + run_folders.doctor_check(cfg) + home_cleanup.doctor_check() + home_backup.doctor_check())
    return checks


def doctor(cfg: Config, show_all: bool = False) -> tuple[str, int]:
    from koi import finished_branches, local_probe
    checks = run_checks(cfg)
    checks += local_probe.prompt_checks(cfg, checks)  # not in run_checks: the hourly health scan must not load a model
    checks += check_skill_use(cfg)
    bad = [c for c in checks if c.required and not c.ok]
    warn = sum(1 for c in checks if not c.ok and not c.required)
    lines = [table(checks, show_all), "",
             f"{cfg.name}: {len(checks)} checks, {len(bad)} failed, {warn} warning(s)"]
    lines += finished_branches.doctor_lines(cfg)
    lines += _idea_lines(cfg, checks)
    return "\n".join(lines), (1 if bad else 0)


def _idea_lines(cfg: Config, checks: list[Check]) -> list[str]:
    """Health alerts are never tickets on a normal project (T-267); list the ideas koi filed in the last 24 hours."""
    import datetime as dt

    from koi import autoideas
    from koi.store import Store
    out: list[str] = []
    try:
        store = Store(cfg.db_path)
        alerts = autoideas.health_alerts(cfg, checks) + autoideas.outcome_alerts(store, cfg.auto_ideas.outcome_streak)
        store.set(autoideas.HEALTH_KEY, json.dumps(alerts))  # what `koi status` and the dashboard show
        if alerts:
            out.append(f"{len(alerts)} health alert(s) shown in koi status; " + (
                "filed as koi-autogenerated tickets (this is the koi project)" if autoideas.is_koi_project(cfg)
                else "alerts only, no tickets on this project"))
        since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=24)).isoformat()
        filed = autoideas.filed_ideas(store, since)
        if filed:
            out.append(f"Ideas filed in the last 24 hours ({len(filed)}):")
            out += [f"  {f['ticket'] or '-'}: {f['text']}" for f in filed[:8]]
    except Exception as e:  # noqa: BLE001
        # never raise from doctor, but say why the alert and idea lines are missing
        out.append(f"koi health: could not read alerts/ideas: {type(e).__name__}")
    return out
