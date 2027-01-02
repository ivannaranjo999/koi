"""A running koi after a change of `runner.*`, `billing.mode` or `project.enabled` (the registry-wide check is
test_live_settings.py)."""

from pathlib import Path

from koi import budget as budget_mod
from koi.runners import RunState

from conftest import FakeRunner, git
from engine_helpers import happy_agent
from live_settings_helpers import NAME, fake_docker, start, turn, write_project

QUIET = {"jobs.disabled": ["tool_update", "image_refresh", "image_need", "image_rebuild", "run_cleanup",
                           "home_cleanup", "backup"],
         "git.release": "manual", "git.push": False, "sweep.enabled": False, "architecture_review.enabled": False}


TWO_SLOTS = {**QUIET, "billing.mode": "api"}  # without a usage reading a subscription runs one agent at a time


def _runs(calls):
    return [c for c in calls if c[:3] == ["docker", "run", "-d"]]


def _after(args, flag):
    return args[args.index(flag) + 1]


def _workdir(args) -> Path:
    return Path(next(a for a in args if a.endswith(":/work")).removesuffix(":/work"))


def test_the_next_run_and_command_get_the_new_limits_and_a_going_run_is_left_alone(repo, tmp_path, monkeypatch):
    calls = fake_docker(monkeypatch)
    old = {**TWO_SLOTS, "runner.cpus": "2", "runner.memory": "4g", "runner.image": "old-image"}
    write_project(repo, old)
    sup = start()
    engine = sup.engines[NAME]
    engine.board.create("first")
    turn(sup)
    first = _runs(calls)[-1]
    assert _after(first, "--cpus") == "2" and "old-image" in first

    write_project(repo, {**old, "runner.cpus": "4", "runner.memory": "6g", "runner.image": "new-image"})
    engine.board.create("second")
    calls.clear()
    turn(sup)
    second = _runs(calls)[-1]
    assert (_after(second, "--cpus"), _after(second, "--memory")) == ("4", "6g")
    assert "new-image" in second and "old-image" not in second
    assert not [c for c in calls if c[1] in ("stop", "rm", "kill")]  # the first run goes on

    script = (_workdir(second) / "ctx" / "run.sh").read_text()
    assert 'export PYTEST_XDIST_AUTO_NUM_WORKERS="${PYTEST_XDIST_AUTO_NUM_WORKERS:-4}"' in script
    prompt = (_workdir(second) / "ctx" / "prompt.md").read_text()
    assert "at most 4 CPUs and 6g of memory" in prompt

    calls.clear()
    engine.runner.run_command(tmp_path, "make test", 5)
    command = _runs(calls) or [c for c in calls if c[1] == "run"]
    args = command[-1]
    assert (_after(args, "--cpus"), _after(args, "--memory")) == ("4", "6g") and "new-image" in args
    assert 'OMP_NUM_THREADS:-4}"' in args[-1] and args[-1].splitlines()[-1] == "make test"


def test_billing_mode_moves_the_budget_both_ways_and_drops_the_old_pause(repo, monkeypatch):
    calls = fake_docker(monkeypatch)
    write_project(repo, QUIET)
    sup = start()
    engine = sup.engines[NAME]
    engine.store.set("paused_until", "2999-01-01T00:00:00+00:00")  # a wait for Claude usage
    engine.store.set("pause_info", "{}")

    api = {**QUIET, "billing.mode": "api", "billing.per_day_usd": 1}
    write_project(repo, api)
    spent = engine.store.add_run("T-0", "builder", "opus")
    engine.store.update_run(spent, status="finished", cost_usd=5.0)
    engine.board.create("over the cap")
    turn(sup)
    assert isinstance(engine.budget, budget_mod.ApiBudget) and sup.sub_budget is None
    assert not _runs(calls)  # the day cap counts before anything starts
    assert "daily cap" in engine.store.get("pause_info")

    engine.store.set("paused", "1")  # a person's pause is not the old budget's
    write_project(repo, QUIET)
    turn(sup)
    assert isinstance(engine.budget, budget_mod.SubscriptionBudget) and engine.budget is sup.sub_budget
    assert engine.store.get("paused_until") is None and engine.store.get("pause_info") is None
    assert engine.store.get("paused") == "1"


class HeldRunner(FakeRunner):
    """Its agents have done their work but keep running until `release`."""

    held = True

    def poll(self, handle, workdir):
        return RunState(True) if self.held else RunState(False, 0)


def test_switching_a_project_off_starts_nothing_and_keeps_the_work_of_running_agents(repo):
    write_project(repo, TWO_SLOTS)
    sup = start(runner=lambda: HeldRunner(happy_agent))
    engine = sup.engines[NAME]
    first = engine.board.create("first")
    sup.tick_engines()
    assert engine.runner.started == [("builder", first.id)]

    write_project(repo, {**TWO_SLOTS, "project.enabled": False})
    second = engine.board.create("second")
    sup.refresh_projects()
    sup.tick_engines()
    assert engine.runner.started == [("builder", first.id)]  # a free slot, but nothing new
    assert "switched off" in engine._resolver_blocker()
    sup.refresh_projects()
    assert sup.engines == {NAME: engine}  # its agent is still running

    engine.runner.held = False
    sup.tick_engines()  # the run ends and its result is taken
    done = engine.board.get(first.id)
    assert engine.runner.started == [("builder", first.id)]
    assert done.meta["branch"] and "feature.py" in git("ls-tree", "--name-only", done.meta["branch"], cwd=repo)
    sup.refresh_projects()
    assert sup.engines == {}

    write_project(repo, TWO_SLOTS)
    sup.refresh_projects()
    sup.tick_engines()
    back = sup.engines[NAME]
    assert ("reviewer", first.id) in back.runner.started and ("builder", second.id) in back.runner.started


def test_switched_on_again_while_draining_with_a_new_work_branch_it_is_there_before_a_run_starts(repo):
    write_project(repo, TWO_SLOTS)
    sup = start(runner=lambda: HeldRunner(happy_agent))
    engine = sup.engines[NAME]
    sup.tick_engines()
    write_project(repo, {**TWO_SLOTS, "project.enabled": False, "git.work_branch": "next"})
    sup.tick_engines()
    assert not git("branch", "--list", "next", cwd=repo).strip()  # nothing is made for a switched-off project

    write_project(repo, {**TWO_SLOTS, "git.work_branch": "next"})
    ticket = engine.board.create("first")
    sup.tick_engines()
    assert engine.runner.started == [("builder", ticket.id)]
    assert git("branch", "--list", "next", cwd=repo).strip()
