"""Every setting koi calls `live` (`restart=False`) reaches a running koi: one case per registry key. A new live
setting fails here until it has a case in CHANGES; one that cannot be applied while koi runs is marked `restart`
(`settings_sections.RESTART_KEYS`)."""

import dataclasses

import pytest

from koi import budget as budget_mod, config as config_mod, home_backup, machine_billing, paths
from koi.settings_registry import REGISTRY

from conftest import git
from live_settings_helpers import NAME, fake_docker, start, turn, write_global, write_project

LIVE = sorted(key for key, setting in REGISTRY.items() if not setting.restart)
KEPT = ("name", "repo", "dir", "state_dir", "secrets")  # never reloaded (Engine._CFG_KEEP)
IN_KOI_YAML = {*machine_billing.KEYS, "backup_secrets"}
OLD = "zz-old"  # part of every old text value that koi must not keep
OLD_NUMBERS = (7771, 7772)
# the work branch is only made when it differs from the release branch
BESIDE = {"git.release_branch": {"git.work_branch": "next"}}


def _tool_models(tool):
    return {f"models.tools.{tool}.{tier}": (f"{OLD}-{tier}", f"new-{tier}") for tier in ("small", "medium", "large")}


# key -> (value at the start of koi, value written while it runs)
CHANGES = {
    "backup_secrets": (False, True),
    "project.enabled": (True, False),
    "tool": ("claude", "codex"),
    "fallback_tool": ("", "codex"),
    "tool_limits": ({"codex": {"runs_per_day": 7771}}, {"codex": {"runs_per_day": 3}}),
    "billing.mode": ("subscription", "api"),
    "billing.max_parallel": (7771, 3),
    "billing.reserve_for_me": (0.11, 0.22),
    "billing.pace": ("even", "burst"),
    "billing.per_ticket_usd": (7771, 3),
    "billing.per_day_usd": (7771, 3),
    "billing.per_month_usd": (7772, 4),
    "runner.image": (f"{OLD}-image", "new-image"),
    "runner.cpus": ("7771", "3"),
    "runner.memory": (f"{OLD}7g", "3g"),
    "runner.tool_versions": ("latest", "pinned"),
    "runner.mounts": ([f"/srv/{OLD}"], ["/srv/new"]),
    "runner.mount_copy_max_mb": (7771, 3),
    "runner.package_cache_gb": (7771, 3),
    "runner.app_command": (f"{OLD} serve", "new serve"),
    "runner.app_url": (f"http://{OLD}", "http://new"),
    "limits.run_timeout_min": (7771, 3),
    "limits.verify_cpus": ("7771", "3"),
    "limits.max_same_file": (7771, 3),
    "git.remote": (f"{OLD}-remote", "new-remote"),
    "git.work_branch": (f"{OLD}-work", "new-work"),
    "git.release_branch": (f"{OLD}-rel", "new-rel"),
    "git.release": ("auto", "manual"),
    "git.version_scheme": ("semantic", "linux"),
    "git.push": (True, False),
    "git.auto_merge": (False, True),
    "git.co_author": (f"{OLD} <a@b.c>", "New <a@b.c>"),
    "git.verify_timeout_min": (7771, 3),
    "git.self_update": (False, True),
    "commands.verify": (f"{OLD} test", "new test"),
    "commands.deploy": ({"prod": {"run": f"{OLD} deploy", "after": "manual"}},
                        {"prod": {"run": "new deploy", "after": "manual"}}),
    "data.remote": ({"db": {"run": f"{OLD} fetch"}}, {"db": {"run": "new fetch"}}),
    "models.small": (f"{OLD}-s", "new-s"),
    "models.medium": (f"{OLD}-m", "new-m"),
    "models.large": (f"{OLD}-l", "new-l"),
    "models.quality_bias": ("cost", "quality"),
    **_tool_models("codex"), **_tool_models("copilot"), **_tool_models("gemini"), **_tool_models("local-ai"),
    **{f"roles.{role}.model": (f"{OLD}-{role}", "opus")
       for role in ("builder", "uiux", "reviewer", "resolver", "architect")},
    "brain.enabled": (True, False),
    "brain.path": (f"/srv/{OLD}/brain", "/srv/new/brain"),
    "knowledge.sources": ([f"/srv/{OLD}.md"], ["/srv/new.md"]),
    "code.small_changes": (False, True),
    "code.max_file_lines": (7771, 3),
    "code.size_exclude": ([f"{OLD}*"], ["new*"]),
    "proof.mode": ("require", "off"),
    "proof.run_command": (f"{OLD} run", "new run"),
    "proof.url": (f"http://{OLD}", "http://new"),
    "mcp.servers": ({"s": {"command": f"{OLD}-server"}}, {"s": {"command": "new-server"}}),
    "skills.roles": ({"builder": [f"{OLD}-skill"]}, {"builder": ["new-skill"]}),
    "sweep.enabled": (True, False),
    "auto_ideas.enabled": (True, False),
    "jobs.disabled": (["backup", f"{OLD}-job"], ["backup"]),
    "runs.keep_days": (7771, 3),
    "architecture_review.enabled": (True, False),
    "local.base_url": (f"http://{OLD}:1/v1", "http://new:1/v1"),
    "local.model": (f"{OLD}-local", "new-local"),
}


def _view(cfg) -> dict:
    return {f.name: getattr(cfg, f.name) for f in dataclasses.fields(cfg) if f.name != "secrets"}


def _sections(cfg) -> list:
    return [v for k, v in _view(cfg).items() if k not in KEPT and not isinstance(v, (str, int, float, type(None)))]


def _held(root, sections) -> list[str]:
    """Where objects reachable from `root` still hold an old section object or an old value."""
    old_ids, seen, found, todo = {id(s) for s in sections}, set(), [], [(root, "supervisor")]
    while todo:
        obj, where = todo.pop()
        if isinstance(obj, str):
            if OLD in obj:
                found.append(f"{where} = {obj!r}")
        elif isinstance(obj, (int, float)):
            if obj in OLD_NUMBERS:
                found.append(f"{where} = {obj!r}")
        elif id(obj) not in seen and not isinstance(obj, type) and not callable(obj):
            seen.add(id(obj))
            if id(obj) in old_ids:
                found.append(f"{where} is an old {type(obj).__name__}")
            elif isinstance(obj, dict):
                todo += [(v, f"{where}[{k!r}]") for k, v in obj.items()] + [(k, where) for k in obj]
            elif isinstance(obj, (list, tuple, set, frozenset)):
                todo += [(v, f"{where}[]") for v in obj]
            else:
                todo += [(v, f"{where}.{k}") for k, v in getattr(obj, "__dict__", {}).items()]
    return found


# ------------------------------------------- settings a running koi keeps something of: what it really uses
def _command_args(sup, calls, tmp_path) -> list[str]:
    calls.clear()
    sup.engines[NAME].runner.run_command(tmp_path, "true", 5)
    return next(args for args in calls if args[1] == "run")


def _branch_exists(sup, branch) -> bool:
    return bool(git("branch", "--list", branch, cwd=sup.engines[NAME].cfg.repo).strip())


USED = {
    "runner.image": lambda sup, calls, tmp: "new-image" in _command_args(sup, calls, tmp),
    "runner.cpus": lambda sup, calls, tmp: "--cpus 3" in " ".join(_command_args(sup, calls, tmp)),
    "runner.memory": lambda sup, calls, tmp: "--memory 3g" in " ".join(_command_args(sup, calls, tmp)),
    "billing.mode": lambda sup, *_: isinstance(sup.engines[NAME].budget, budget_mod.ApiBudget) and not sup.sub_budget,
    "billing.max_parallel": lambda sup, *_: sup.engines[NAME].budget.cfg.billing.max_parallel == 3,
    "billing.reserve_for_me": lambda sup, *_: sup.sub_budget.cfg.billing.reserve_for_me == 0.22,
    "billing.pace": lambda sup, *_: sup.sub_budget.cfg.billing.pace == "burst",
    "tool": lambda sup, *_: isinstance(sup.engines[NAME].budget, budget_mod.ToolOnlyBudget),
    "project.enabled": lambda sup, *_: turn(sup) or NAME not in sup.engines,  # it leaves on the next turn
    "git.work_branch": lambda sup, *_: _branch_exists(sup, "new-work"),
    "git.release_branch": lambda sup, *_: sup.engines[NAME]._work_branch_checked[2] == "new-rel",
    "backup_secrets": lambda sup, *_: "with secrets" in home_backup.job(by_hand=True),
}


@pytest.mark.parametrize("key", LIVE)
def test_live_setting_applies_to_a_running_koi(key, repo, tmp_path, monkeypatch):
    assert key in CHANGES, f"{key} is shown as live: add a case here, or mark it `restart` in the registry"
    old, new = CHANGES[key]
    calls = fake_docker(monkeypatch)
    for branch in (f"{OLD}-rel", "new-rel"):
        git("branch", branch, cwd=repo)

    def write(value):
        project = {**BESIDE.get(key, {}), **({} if key in IN_KOI_YAML else {key: value})}
        write_project(repo, project)
        if key in IN_KOI_YAML:
            write_global({key if key == "backup_secrets" else f"defaults.{key}": value})

    for name in (f"{OLD}-skill", "new-skill"):  # a skill must exist to be assigned
        (paths.skills_dir() / name).mkdir(parents=True)
        (paths.skills_dir() / name / "SKILL.md").write_text(f"---\nname: {name}\ndescription: d\n---\n")

    write(old)
    sup = start()
    turn(sup)
    engine = sup.engines[NAME]
    before, sections = _view(engine.cfg), _sections(engine.cfg)

    write(new)
    turn(sup)

    if key == "backup_secrets":
        assert config_mod.load_global().backup_secrets is True
    else:
        fresh = _view(config_mod.load(NAME))
        assert fresh != before, "the two values of this case read the same"
        assert _view(engine.cfg) == fresh
    if key in USED:
        assert USED[key](sup, calls, tmp_path), f"the running koi still uses the old {key}"
    if key != "project.enabled":  # a switched-off project is gone as a whole
        assert not _held(sup, sections)


def test_every_case_is_a_live_setting():
    assert set(CHANGES) == set(LIVE)
