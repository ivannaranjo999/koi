"""Friendly questions for `koi init` / `koi create project --repo` and the NEXT STEPS list. Never prints secret values."""

from __future__ import annotations

from pathlib import Path

from koi import detect as detect_mod, prompt as prompt_mod


detect_verify = detect_mod.detect_verify
detect_branch = detect_mod.detect_branch


def ask(prompt: str, default: str = "", input_fn=None) -> str:
    return prompt_mod.ask(prompt, default, input_fn)


def ask_yes_no(prompt: str, default: bool = False, input_fn=None) -> bool:
    return prompt_mod.confirm(prompt, default, input_fn)


def _tool_step(cfg, check) -> str:
    """The step for something an AI tool misses (`check.tool` and `check.need`, see `doctor.Check`)."""
    from koi import paths
    from koi.executors import credentials

    if check.need in ("login", "server"):
        return credentials.login_steps(check.tool, cfg.billing.mode, str(paths.secrets_env()), cfg.local)
    if check.tool == "claude" and check.need == "cli":
        return "Install Claude Code (https://claude.com/claude-code) so `claude` is on PATH"
    return check.fix[:1].upper() + check.fix[1:]


def _wants_pr_key(cfg) -> bool:
    """An existing project on GitHub whose work should end as pull requests, without the token they need."""
    from koi import gitremote, project_kind

    g = cfg.git
    return bool(project_kind.small(cfg) and g.push and g.open_pr and not g.auto_merge and not cfg.secret("GITHUB_TOKEN")
                and gitremote.github_slug(cfg.repo, g.remote))


def next_steps(cfg, checks, running: bool) -> list[str]:
    """Numbered, short steps for what is still missing."""
    from koi.config import load_global

    steps: list[str] = []
    for c in checks:
        if c.ok:
            continue
        if c.tool and c.need:
            steps.append(_tool_step(cfg, c))
        elif c.name == "docker":
            steps.append(f"Start Docker (or switch to `runner.kind: local` in {cfg.config_path})")
        elif c.name == "agent image":
            steps.append("Build the agent image: `koi run image`")
        elif c.name == "remote":
            steps.append(f"Add a git remote (`git remote add {cfg.git.remote} <url>`) and check `git push` works, "
                         f"or set `git.push: false` in {cfg.config_path}")
        elif c.name == "base branch":
            steps.append(f"Make a first commit on {cfg.git.release_branch!r} or fix `git.release_branch` in {cfg.config_path}")
        elif c.name == "repo":
            steps.append(f"Fix `repo:` in {cfg.config_path}")
        elif c.name == "subscription usage":
            steps.append("Log in to Claude with your subscription: `claude /login`")
        elif c.required:
            steps.append(f"Fix {c.name}: {c.fix or c.detail}")
    steps = list(dict.fromkeys(steps))  # codex and local-ai share a CLI: one step is enough
    if _wants_pr_key(cfg):
        steps.append(f"Let koi open pull requests: `koi set config GITHUB_TOKEN -p {cfg.name}` (fine-grained token, this repo "
                     "only, Contents and Pull requests: write). Without it you get a link that opens each one")
    if not running:
        steps.append("Start koi: `koi up -d`")
    steps.append('Give it a first idea: `koi idea "what you want built"`')
    steps.append(f"Watch it work on the dashboard: http://localhost:{load_global().dashboard_port}")
    if len(steps) == 2 and running:
        return ["All set."] + [f"{i}. {s}" for i, s in enumerate(steps, 1)]
    return [f"{i}. {s}" for i, s in enumerate(steps, 1)]


def report(pdir: Path, running: bool) -> None:
    """Run doctor on the new project and print the NEXT STEPS."""
    from koi import config as config_mod, doctor

    cfg = config_mod.load(pdir.name)
    checks = doctor.run_checks(cfg)
    print("\nChecking the setup:")
    for c in checks:
        print("  " + c.line().replace("\n", "\n  "))
    lines = next_steps(cfg, checks, running)
    print("\nNEXT STEPS" if lines[0] != "All set." else "\nAll set. NEXT STEPS")
    print("\n".join(lines[1:] if lines[0] == "All set." else lines))
