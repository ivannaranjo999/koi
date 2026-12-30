"""`koi get projects` and `koi describe project`: the projects koi knows, and one with the summary agents read."""
from __future__ import annotations

import json

from koi import cli, config as config_mod, paths, project_kind, textfmt
from koi.board import Board
from koi.things import output


def _states() -> dict:
    """What the running koi says about each project; empty when it is stopped."""
    try:
        return json.loads(paths.state_json().read_text()).get("projects", {}) if cli._pid_alive() else {}
    except (OSError, ValueError):
        return {}


def _state(name: str, states: dict) -> str:
    return states.get(name, {}).get("state", "?" if cli._pid_alive() else "stopped")


def _row(name: str, states: dict) -> dict:
    try:
        cfg = config_mod.load(name, with_secrets=False)
    except Exception as e:  # noqa: BLE001 - one broken file must not hide the other projects
        return {"name": name, "state": "error", "billing": None, "merges": None, "changes": None, "repo": None, "error": str(e)}
    return {"name": cfg.name, "state": _state(cfg.name, states), "billing": cfg.billing.mode,
            "merges": "koi" if cfg.git.auto_merge else "you", "changes": project_kind.word(cfg), "repo": str(cfg.repo),
            "error": None}


def get_projects(args) -> int:
    only = args.name or args.project
    if only and not config_mod.exists(only):
        raise SystemExit(f"koi: no project named {only!r} (see `koi get projects`)")
    states = _states()
    rows = [_row(n, states) for n in ([only] if only else config_mod.projects())]
    if args.output:
        output.show(args.output, rows[0] if only else rows, ident=lambda r: r["name"])
        return 0
    if not rows:
        return textfmt.empty("No projects yet: koi create project NAME --idea \"...\", or koi init in a repo.")
    print(textfmt.table(["NAME", "STATE", "BILLING", "MERGES", "CHANGES", "REPO"],
                        [(r["name"], r["state"], r["billing"] or "-", r["merges"] or "-", r["changes"] or "-",
                          r["repo"] or textfmt.plain(r["error"])) for r in rows]))
    return 0


def describe_project(args) -> int:
    """The facts of the project, then the summary agents read."""
    cfg = config_mod.find_project(args.name or args.project)
    print(textfmt.kv([
        ("Name", cfg.name), ("State", _state(cfg.name, _states())), ("Repository", cfg.repo),
        ("Branches", f"work on {cfg.git.work_branch}, release from {cfg.git.release_branch}"),
        ("Changes", project_kind.sentence(cfg)), ("Merges", "koi" if cfg.git.auto_merge else "you"),
        ("Test command", cfg.commands.verify or "-"),
        ("AI tool", cfg.tool), ("Runner", cfg.runner.kind), ("Billing", cfg.billing.mode),
        ("Workflow", f"{cfg.workflow.name} ({', '.join(cfg.workflow.ids)})"),
        ("Settings", paths.project_config(cfg.name)), ("Board", cfg.board_dir)]))
    summary = Board.for_config(cfg).summary_path
    if not summary.is_file():
        return textfmt.empty(f"No project summary yet: an agent writes {summary} during its first runs.")
    print("\n" + textfmt.section("Summary (what agents read)", summary.read_text().rstrip("\n")))
    return 0
