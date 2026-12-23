"""`koi doctor` check of `commands.deploy`. Reads settings only: it never runs a deploy or health command."""
from __future__ import annotations

from koi.config import Config
from koi.doctor import Check


def check_deploy(cfg: Config) -> list[Check]:
    """One check listing the environments, a warning when something looks wrong; nothing without environments."""
    envs = list(cfg.deploy.values())
    if not envs:
        return []
    problems, fixes = [], []
    releases = [e.name for e in envs if e.after == "release"]
    if releases and cfg.git.release == "manual":
        problems.append(f"{', '.join(releases)}: after release, but git.release is manual (only `koi release` releases)")
        fixes.append("set git.release to auto, or keep it and release by hand")
    blind = [e.name for e in envs if not e.health]
    if blind:
        problems.append(f"{', '.join(blind)}: no health command, so koi cannot tell whether a deploy worked")
        fixes.append("add `health` with `koi config edit` (docs/deploy.md)")
    listed = ", ".join(f"{e.name} ({e.when})" for e in envs) + "; settings only, koi does not run deploys yet"
    return [Check("deploy", not problems, "; ".join(problems) or listed, "; ".join(fixes), required=False)]
