"""`koi doctor`: check a project's setup and say exactly what to fix. Never prints secret values."""

from __future__ import annotations

import os
import secrets
import re
import shutil
import stat
import sys
import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

import yaml

from koi import codesize, gitops, migrate, paths, usage
from koi.executors import credentials
from koi import config as config_mod
from koi.config import Config
from koi.mcp_doctor import check_mcp  # noqa: F401 - re-exported


@dataclass
class Check:
    name: str
    ok: bool
    detail: str = ""
    fix: str = ""
    required: bool = True

    @property
    def status(self) -> str:
        """ok, warn (optional check failed) or fail (required check failed)."""
        return "ok" if self.ok else "fail" if self.required else "warn"

    def line(self) -> str:
        """`fail  name: detail` plus an indented `fix:` line (the setup wizard prints checks one by one)."""
        text = f"{self.status:<4}  {self.name}" + (f": {self.detail}" if self.detail else "")
        return text + (f"\n      fix: {self.fix}" if self.fix and not self.ok else "")


def table(checks: list[Check]) -> str:
    """STATUS CHECK DETAIL, then a `To fix:` list for every check that is not ok (T-383)."""
    from koi.textfmt import plain, table as tbl

    out = [tbl(["STATUS", "CHECK", "DETAIL"], [(c.status, c.name, plain(c.detail) or "-") for c in checks], flex=2)]
    fixes = [c for c in checks if not c.ok and c.fix]
    if fixes:
        out += ["", "To fix:"] + [f"  {c.name}: {plain(c.fix)}" for c in fixes]
    return "\n".join(out)


def _run(cmd: list[str], timeout: int = 20) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None


def _claude_version(cmd: list[str], timeout: int = 20) -> str | None:
    proc = _run(cmd, timeout)
    if proc is None or proc.returncode != 0 or not proc.stdout.strip():
        return None
    return proc.stdout.strip().splitlines()[0]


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


def check_runner(cfg: Config) -> list[Check]:
    if cfg.runner.kind == "local":
        found = shutil.which("claude")
        ver = _claude_version(["claude", "--version"]) if found else None
        return [Check("claude CLI", bool(found), ("found on PATH" + (f", {ver}" if ver else "")) if found else "not on PATH",
                      "install Claude Code (https://claude.com/claude-code) and make sure `claude` is on PATH")]
    proc = _run(["docker", "info"])
    if proc is None or proc.returncode != 0:
        return [Check("docker", False, "not reachable", "install/start Docker and make sure your user can run `docker info`")]
    out = [Check("docker", True, "reachable")]
    img = _run(["docker", "image", "inspect", cfg.runner.image])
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
        ver = _claude_version(["docker", "run", "--rm", "--entrypoint", "claude", cfg.runner.image, "--version"], 60)
        out.append(Check("claude version", ver is not None, ver or "could not be read from the image",
                         "rebuild with `koi system image build`", required=False))
        shot = _claude_version(["docker", "run", "--rm", "--entrypoint", "koi-shot", cfg.runner.image, "--version"], 60)
        out.append(Check("browser", shot is not None, shot or "koi-shot (headless Chromium) is not in the image",
                         "run `koi system image build` (without --no-browser)", required=False))
    return out


def check_credentials(cfg: Config) -> list[Check]:
    env_file = paths.secrets_env()
    if cfg.billing.mode == "api":
        var = "ANTHROPIC_API_KEY"
        need = True
    else:
        var = "CLAUDE_CODE_OAUTH_TOKEN"
    present = bool(cfg.secret(var))
    return [Check(f"credentials ({var})", present, "set" if present else "missing",
                  f"add {var}=... to {env_file} (or {cfg.env_path} for this project only)" + (" (get it with `claude setup-token`)" if var == "CLAUDE_CODE_OAUTH_TOKEN" else ""))]


def tools_in_use(cfg: Config) -> dict[str, list[str]]:
    """Executors this project can run -> where they are used (`project`, `stage <id>`), unknown names skipped."""
    from koi import executors
    use: dict[str, list[str]] = {}
    if cfg.tool != executors.DEFAULT or any(not s.tool for s in cfg.workflow.stages if s.kind != "human"):
        use.setdefault(cfg.tool, []).append("project")
    for s in cfg.workflow.stages:
        if s.tool:
            use.setdefault(s.tool, []).append(f"stage {s.id}")
    return use


def check_tools(cfg: Config) -> list[Check]:
    """For each non-Claude executor in use: its binary, credential variable names (never values) and billing.
    Problems are warnings that name the stage; Claude has its own checks above."""
    from koi import executors
    out: list[Check] = []
    for tool, where in sorted(tools_in_use(cfg).items()):
        if tool == executors.DEFAULT:
            continue
        try:
            needs = executors.get(tool).needs
        except executors.UnknownExecutorError as e:
            out.append(Check(f"tool {tool}", False, f"{e} (used by {', '.join(where)})",
                             "pick a known tool in koi.yaml or the workflow", required=False))
            continue
        label = f"tool {tool} ({', '.join(where)})"
        if tool == "command":  # a shell command, no binary or credentials of its own
            out.append(Check(label, True, "billing none", required=False))
            continue
        out.append(Check(label, True, f"billing {needs.billing}", required=False))
        if cfg.runner.kind == "local":
            found = bool(shutil.which(needs.binary))
            where_txt = "on PATH"
            fix = f"install `{needs.binary}` and put it on PATH"
        else:
            r = _run(["docker", "run", "--rm", "--entrypoint", "sh", cfg.runner.image, "-c", f"command -v {needs.binary}"], 60)
            found = r is not None and r.returncode == 0
            where_txt = f"in image {cfg.runner.image}"
            fix = f"add `{needs.binary}` to the agent image (`koi system image build`)"
        out.append(Check(f"{tool} binary `{needs.binary}`", found, where_txt if found else f"not found {where_txt}; "
                         f"needed by {', '.join(where)}", fix, required=False))
        for var in needs.env:
            present = bool(cfg.secret(var)) or (var == "OPENAI_API_KEY" and bool(credentials.auth_files(tool)))
            out.append(Check(f"{tool} credential {var}", present, "set" if present else f"missing; needed by {', '.join(where)}",
                             f"add {var}=... to {paths.secrets_env()} (or {cfg.env_path})", required=False))
        lim = (cfg.tool_limits.get(tool) or {}).get("runs_per_day")
        if needs.billing == "api" and lim is None:
            out.append(Check(f"{tool} run cap", False, "no tool_limits runs_per_day: usage is only capped by the $ budget",
                             f"optional: set `tool_limits: {{{tool}: {{runs_per_day: 20}}}}` in {cfg.config_path}", required=False))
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
    if cfg.billing.mode != "subscription":
        return []
    text = usage.fetch_raw()
    if text is None:
        return [Check("subscription usage", False, "`claude -p \"/usage\"` could not be read",
                      "make sure `claude` is installed and logged in with your subscription (`claude /login`)")]
    u = usage.parse(text)
    if u is None:
        return [Check("subscription usage format", False, "usage format not understood",
                      "run `koi usage --full` and report the format", required=False)]
    unknown = [name for name, w in _labelled_windows(u) if w.resets is None]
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
    missing = []
    if not has_token:
        missing.append(f"TELEGRAM_BOT_TOKEN in {paths.secrets_env()}")
    if not cfg.telegram.chat_ids:
        missing.append(f"`telegram.chat_ids` in {cfg.config_path}")
    return [Check("telegram", False, "not configured (optional)", "set " + " and ".join(missing), required=False)]


def check_layout(cfg: Config) -> list[Check]:
    out: list[Check] = []
    left = migrate.leftovers()
    if left:
        out.append(Check("old ~/.koi layout", False, "leftovers: " + ", ".join(left),
                         "start koi (`koi up`) to migrate", required=False))
    unknown = migrate.unknown_leftovers()
    if unknown:
        out.append(Check("unknown ~/.koi items", False, "not part of the layout: " + ", ".join(n for n, _ in unknown),
                         "; ".join(f"{n}: {fix}" for n, fix in unknown), required=False))
    return out


def check_tickets(cfg: Config) -> list[Check]:
    from koi.board import Board
    if not cfg.board_dir.exists():
        return []
    bad = Board.for_config(cfg).broken()
    if not bad:
        return [Check("ticket files", True, "all headers parse")]
    return [Check("ticket files", False, "; ".join(b.describe() for b in bad),
                  f"edit the file(s) in {cfg.board_dir}: {bad[0].HINT}")]


def check_routing(cfg: Config) -> list[Check]:
    """Informational: a `models.routing` override that only repeats the built-in default."""
    import yaml
    from koi.config import _default_routing
    try:
        raw = (yaml.safe_load(cfg.config_path.read_text()) or {}).get("models") or {}
    except (OSError, yaml.YAMLError):
        return []
    defaults = _default_routing()
    same = [f"{role}.{cx}" for role, table in (raw.get("routing") or {}).items() if isinstance(table, dict)
            for cx, tier in table.items() if defaults.get(role, {}).get(cx) == tier]
    if not same:
        return []
    return [Check("models.routing", True, "redundant overrides equal the default: " + ", ".join(same),
                  "optional: remove them from models.routing", required=False)]


def check_dashboard_lan(cfg: Config) -> list[Check]:
    try:
        on = config_mod.load_global().dashboard_lan
    except Exception:
        return []
    if not on:
        return []
    return [Check("dashboard on the LAN", False, "dashboard reachable on the local network over plain HTTP",
                  "use only a network you trust; turn off with `koi dash --no-lan`; `koi dash revoke --all` signs devices out",
                  required=False)]


def check_brain_pending(cfg: Config) -> list[Check]:
    from koi import ops
    from koi.board import Board
    if not cfg.board_dir.exists():
        return []
    if not cfg.brain.enabled:
        return [Check("brain pending notes", True, "brain is off", required=False)]
    ids = [t.id for t in ops.settled_pending(cfg, Board.for_config(cfg))]
    if not ids:
        return [Check("brain pending notes", True, "none left over", required=False)]
    return [Check("brain pending notes", False, "notes of finished tickets not applied: " + ", ".join(ids),
                  "`koi up` settles them automatically", required=False)]


_SKILL_LINK = re.compile(r"\]\(([^)\s]+)\)")


def _skill_problems(folder: Path) -> list[str]:
    """Why a skill would not load in a run (empty = it loads): the folder is valid, SKILL.md is readable, and
    relative markdown links in SKILL.md point at files that exist inside the folder (the run copies only that)."""
    from koi import skills as skills_mod
    errs = skills_mod.problems(folder)
    if errs:
        return errs
    try:
        text = (folder / "SKILL.md").read_text(errors="replace")
    except OSError as e:
        return [f"SKILL.md unreadable: {e.strerror or e}"]
    root = folder.resolve()
    for target in _SKILL_LINK.findall(text):
        rel = target.split("#", 1)[0]
        if not rel or rel.startswith("#") or "://" in rel or rel.startswith("mailto:"):
            continue
        try:
            (folder / rel).resolve().relative_to(root)
        except ValueError:
            errs.append(f"link {rel} points outside the skill folder")
            continue
        if not (folder / rel).exists():
            errs.append(f"link {rel} not found")
    return errs


def check_skills(cfg: Config) -> list[Check]:
    """Per role: the skills it gets (bundled or user) and whether each loads. Warnings only."""
    from koi import skills as skills_mod
    roles = getattr(getattr(cfg, "skills", None), "roles", None) or {}
    if not roles:
        return [Check("skills", True, "none assigned to a role (koi skill ls; koi skill assign ROLE NAME)",
                      required=False)]
    known = skills_mod.discover()
    out: list[Check] = []
    for role in sorted(roles):
        good, bad = [], []
        for name in roles[role] or []:
            sk = known.get(name)
            if sk is None:
                bad.append(f"{name} (not found)")
                continue
            errs = _skill_problems(sk.path)
            if errs:
                bad.append(f"{name} ({'; '.join(errs)})")
            else:
                good.append(f"{name} [{sk.source}]")
        detail = ", ".join(good) or "none"
        if bad:
            detail += "; broken: " + "; ".join(bad)
        out.append(Check(f"skills {role}", not bad, detail,
                         "fix the skill (koi skill ls) or unassign it (koi skill assign ROLE ...)" if bad else "",
                         required=False))
    return out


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
        out.append(Check("verify command", True, f"{g.verify_command} (setting git.verify_command)", required=False))
    elif det.verify_command:
        out.append(Check("verify command", True, f"{det.verify_command} (detected {det.verify_source})", required=False))
    cmd, src = ((g.check_command, "setting git.check_command") if g.check_command
                else (det.check_command, f"detected: {det.check_source}") if det.check_command else ("", ""))
    if cmd:
        if cmd.split()[:2] == ["koi", "ci-check"]:
            ok, why = smoke_check_command(cfg)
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


def _ci_runtimes_in_image(cfg: Config, name: str, vers: list[str], runner=None) -> list[Check]:
    """CI runtime versions inside the agent image, where `koi ci-check` runs with the docker runner. A python the
    image lacks is fine when the image has uv (ci_parity fetches it). Never raises; no check when docker is down."""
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


def run_checks(cfg: Config) -> list[Check]:
    checks: list[Check] = []
    for fn in (check_repo, check_runner, check_mcp, check_credentials, check_env_perms, check_usage, check_tools, check_telegram, check_layout, check_tickets, check_routing, check_dashboard_lan, check_brain_pending, check_skills, check_sweep_lane, check_ci, check_routines, check_issues, codesize.doctor_check):
        checks.extend(fn(cfg))
    from koi import parity
    checks.extend(parity.runtime_checks(cfg))
    return checks


def check_routines(cfg: Config) -> list[Check]:
    """Warning (never a failure) for routines that are overdue or never ran; silent otherwise."""
    import datetime as dt

    from koi import digest
    from koi.board import Board
    from koi.store import Store
    try:
        rows = digest.attention_routines(cfg, Store(cfg.db_path), Board.for_config(cfg), dt.datetime.now(dt.timezone.utc))
    except Exception:  # noqa: BLE001
        return []
    bad = [f"{r['name']} ({r['chip']})" for r in rows if r["chip"] in ("overdue", "never ran")]
    if not bad:
        return []
    return [Check("routines", False, ", ".join(bad), "see `koi job ls`; run one with `koi job run NAME`", required=False)]


def check_issues(cfg: Config) -> list[Check]:
    """Issue mirror: only when issues.mode is mirror. Never prints the token; a network failure is a warning."""
    if cfg.issues.mode != "mirror":
        return []
    from koi.issues import setup
    try:
        provider, found, problem = setup.resolve(cfg)
    except Exception as e:  # noqa: BLE001
        return [Check("issues", False, f"could not read the git remote: {type(e).__name__}", required=False)]
    if provider is None:
        return [Check("issues", False, problem, "see docs/storage.md (Issue mirror)", required=False)]
    where = f"{found[0]} {found[2]}"
    try:
        ok, msg = provider.check()
    except Exception as e:  # noqa: BLE001
        return [Check("issues", False, f"{where}: token set, check failed ({type(e).__name__})",
                      "network or host problem; the mirror retries by itself", required=False)]
    if not ok:
        return [Check("issues", False, f"{where}: token set, {msg}", "check the token scope (issues write)", required=False)]
    return [Check("issues", True, f"{where}: token set, {msg}")]


def doctor(cfg: Config) -> tuple[str, int]:
    checks = run_checks(cfg)
    bad = [c for c in checks if c.required and not c.ok]
    warn = sum(1 for c in checks if not c.ok and not c.required)
    lines = [table(checks), "",
             f"{cfg.name}: {len(checks)} checks, {len(bad)} failed, {warn} warning(s)"
             + ("" if not bad else "; see To fix")]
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
