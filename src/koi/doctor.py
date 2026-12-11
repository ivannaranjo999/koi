"""`koi doctor`: check a project's setup and say exactly what to fix. Never prints secret values."""

from __future__ import annotations

import shutil
import stat
import subprocess
from dataclasses import dataclass

from koi import gitops, migrate, paths, usage
from koi import config as config_mod
from koi.config import Config


@dataclass
class Check:
    name: str
    ok: bool
    detail: str = ""
    fix: str = ""
    required: bool = True

    def line(self) -> str:
        if self.ok:
            return f"✔ {self.name}" + (f": {self.detail}" if self.detail else "")
        mark = "✗" if self.required else "·"
        text = f"{mark} {self.name}" + (f": {self.detail}" if self.detail else "")
        return text + (f"\n    fix: {self.fix}" if self.fix else "")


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
        return [Check("claude CLI", bool(found), ("found on PATH" + (f" · {ver}" if ver else "")) if found else "not on PATH",
                      "install Claude Code (https://claude.com/claude-code) and make sure `claude` is on PATH")]
    proc = _run(["docker", "info"])
    if proc is None or proc.returncode != 0:
        return [Check("docker", False, "not reachable", "install/start Docker and make sure your user can run `docker info`")]
    out = [Check("docker", True, "reachable")]
    img = _run(["docker", "image", "inspect", cfg.runner.image])
    ok = img is not None and img.returncode == 0
    out.append(Check("agent image", ok, cfg.runner.image if ok else f"{cfg.runner.image} not found", "run `koi image build`"))
    if ok:
        ver = _claude_version(["docker", "run", "--rm", "--entrypoint", "claude", cfg.runner.image, "--version"], 60)
        out.append(Check("claude version", ver is not None, ver or "could not be read from the image",
                         "rebuild with `koi image build`", required=False))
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
            fix = f"add `{needs.binary}` to the agent image (`koi image build`)"
        out.append(Check(f"{tool} binary `{needs.binary}`", found, where_txt if found else f"not found {where_txt}; "
                         f"needed by {', '.join(where)}", fix, required=False))
        for var in needs.env:
            present = bool(cfg.secret(var))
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
    if cfg.billing.mode != "subscription":
        return []
    u = usage.fetch()
    if not u:
        return [Check("subscription usage", False, "`claude -p \"/usage\"` could not be read",
                      "make sure `claude` is installed and logged in with your subscription (`claude /login`)")]
    return [Check("subscription usage", True, u.summary())]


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
    bad = Board(cfg.board_dir).broken()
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


def run_checks(cfg: Config) -> list[Check]:
    checks: list[Check] = []
    for fn in (check_repo, check_runner, check_credentials, check_env_perms, check_usage, check_tools, check_telegram, check_layout, check_tickets, check_routing, check_dashboard_lan):
        checks.extend(fn(cfg))
    return checks


def doctor(cfg: Config) -> tuple[str, int]:
    checks = run_checks(cfg)
    bad = [c for c in checks if c.required and not c.ok]
    lines = [f"koi doctor · {cfg.name}"] + [c.line() for c in checks]
    lines.append("All required checks passed." if not bad else f"{len(bad)} required check(s) failed.")
    return "\n".join(lines), (1 if bad else 0)
