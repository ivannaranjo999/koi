"""End-to-end pipeline tests with a fake runner standing in for Claude Code."""

from koi.board import Board
from koi.budget import Gate
from koi.engine import Engine
from koi.store import Store

from conftest import FakeRunner, git, write_result


class FixedBudget:
    def __init__(self, allowed=2, resume_at=None):
        self.allowed, self.resume_at = allowed, resume_at

    def gate(self, fresh=False):
        return Gate(self.allowed, "test", self.resume_at)

    def ticket_over_budget(self, tid):
        return False

    def run_budget_usd(self, tid):
        return None


def make_engine(cfg, script, budget=None):
    store = Store(cfg.db_path)
    return Engine(cfg, runner=FakeRunner(script), budget=budget or FixedBudget(),
                  notifier=lambda *a, **k: store.event("notice", a[0]), store=store)


def happy_agent(role, spec, verdicts=None):
    repo = spec.workdir / "repo"
    if role == "planner":
        write_result(spec, {"status": "success", "next_role": "programmer", "summary": "plan"}, "# plan\nstep 1\n")
    elif role == "programmer":
        (repo / "feature.py").write_text(f"print('hi')  # run {spec.run_id}\n")
        git("add", ".", cwd=repo)
        git("commit", "-q", "-m", f"{spec.ticket_id}: feature", cwd=repo)
        write_result(spec, {"status": "success", "summary": "built"})
    elif role == "reviewer":
        assert "feature.py" in (spec.workdir / "ctx" / "diff.patch").read_text()
        verdict = verdicts.pop(0) if verdicts else "approve"
        write_result(spec, {"status": "success", "verdict": verdict, "summary": "reviewed"})
    elif role == "tester":
        write_result(spec, {"status": "success", "verdict": "pass", "summary": "tested"})


def run_until_quiet(engine, ticks=20):
    for _ in range(ticks):
        engine.tick()


def test_goal_goes_all_the_way_to_ready_to_merge(cfg):
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Add feature")
    run_until_quiet(e)
    t = e.board.get(t.id)
    assert t.status == "ready_to_merge"
    assert [r for r, _ in e.runner.started] == ["planner", "programmer", "reviewer", "tester"]
    branch = t.meta["branch"]
    assert git("show", f"{branch}:feature.py", cwd=cfg.repo).startswith("print('hi')")
    assert [p.name for p in e.board.handoffs(t.id)] == [
        "01-planner.md", "02-programmer.md", "03-reviewer.md", "04-tester.md"]
    assert e.store.cost_for_ticket(t.id) > 0
    # human merges -> done
    git("merge", "-q", "--no-ff", "-m", "merge", branch, cwd=cfg.repo)
    e.sync_remote(force=True)
    assert e.board.get(t.id).status == "done"


def test_review_changes_requested_goes_back_to_programmer(cfg):
    verdicts = ["changes_requested", "approve"]
    e = make_engine(cfg, lambda role, spec: happy_agent(role, spec, verdicts))
    t = e.board.create("Add feature")
    run_until_quiet(e)
    assert e.board.get(t.id).status == "ready_to_merge"
    roles = [r for r, _ in e.runner.started]
    assert roles == ["planner", "programmer", "reviewer", "programmer", "reviewer", "tester"]


def test_repeated_failures_escalate_to_human(cfg):
    def broken(role, spec):
        (spec.workdir / "out" / "stream.jsonl").write_text("")  # crashed, no result

    e = make_engine(cfg, broken)
    t = e.board.create("Doomed")
    run_until_quiet(e, 5)
    t = e.board.get(t.id)
    assert t.status == "needs_human"
    assert t.meta["return_to"] == "backlog"
    assert len(e.runner.started) == cfg.limits.max_attempts


def test_planner_split_creates_dependent_tickets(cfg):
    def splitter(role, spec):
        if role == "planner":
            d = spec.workdir / "out" / "tickets"
            (d / "01-model.md").write_text("---\ntitle: Data model\nrole: programmer\npriority: 1\n---\n## Plan\nx\n")
            (d / "02-ui.md").write_text("---\ntitle: Screen\nrole: uiux\ndepends_on: [01]\n---\n## Plan\ny\n")
            write_result(spec, {"status": "success", "summary": "split"})

    e = make_engine(cfg, splitter)
    goal = e.board.create("Big goal")
    e.tick()  # start planner
    e.tick()  # collect result
    assert e.board.get(goal.id).status == "done"
    a, b = e.board.get("T-002"), e.board.get("T-003")
    assert a.status in ("planned", "in_progress") and (a.role, b.role) == ("programmer", "uiux")
    assert b.status == "planned"  # waits for T-002
    assert b.depends_on == ["T-002"]
    assert b.meta["parent"] == goal.id


def test_dependencies_wait_until_done(cfg):
    e = make_engine(cfg, happy_agent)
    first = e.board.create("First", status="planned", role="programmer")
    second = e.board.create("Second", status="planned", role="programmer", depends_on=[first.id])
    e.tick()
    started = [tid for _, tid in e.runner.started]
    assert first.id in started and second.id not in started


def test_budget_zero_pauses_with_resume_time(cfg):
    import datetime as dt

    resume = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=2)
    e = make_engine(cfg, happy_agent, FixedBudget(0, resume))
    e.board.create("Waits")
    e.tick()
    assert not e.runner.started
    assert e.paused_until() == resume.replace(microsecond=resume.microsecond)


def test_limit_error_interrupts_without_counting_attempt(cfg):
    def limited(role, spec):
        write_result(spec, {}, is_error=True, text="Claude usage limit reached. Your limit resets 7pm")

    e = make_engine(cfg, limited)
    t = e.board.create("Hits limit")
    e.tick()  # start
    e.tick()  # finish -> interrupted, paused
    t = e.board.get(t.id)
    assert t.status == "backlog" and int(t.meta.get("attempts") or 0) == 0
    assert e.paused_until() is not None
    assert e.store.runs(t.id)[0]["status"] == "interrupted"


def test_human_pause_blocks_scheduling(cfg):
    e = make_engine(cfg, happy_agent)
    e.store.set("paused", "1")
    e.board.create("Nope")
    e.tick()
    assert not e.runner.started


def test_board_files_are_plain_markdown(cfg):
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Readable")
    run_until_quiet(e)
    text = Board(cfg.board_dir).get(t.id).path.read_text()
    assert text.startswith("---\nid: T-001\n") and "## Log" in text


def test_missing_login_pauses_everything_without_burning_attempts(cfg):
    def no_login(role, spec):
        write_result(spec, {}, is_error=True, text="Not logged in · Please run /login")

    e = make_engine(cfg, no_login)
    t = e.board.create("Needs login")
    e.tick()
    e.tick()
    t = e.board.get(t.id)
    assert t.status == "backlog" and int(t.meta.get("attempts") or 0) == 0
    assert e.store.get("paused") == "1"
    assert e.store.runs(t.id)[0]["outcome"] == "no_credential"


def test_failed_push_is_retried_on_sync(cfg, tmp_path):
    remote = tmp_path / "remote.git"
    git("init", "-q", "--bare", str(remote), cwd=tmp_path)
    git("remote", "add", "origin", str(remote), cwd=cfg.repo)
    git("push", "-q", "origin", "main", cwd=cfg.repo)
    cfg.git.push = True
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Ship it")
    real_push = __import__("koi.gitops", fromlist=["push"]).push
    import koi.gitops as g

    def broken_push(*a, **k):
        raise g.GitError("no access yet")

    g.push = broken_push
    try:
        run_until_quiet(e)
    finally:
        g.push = real_push
    branch = e.board.get(t.id).meta["branch"]
    assert e.board.get(t.id).status == "ready_to_merge"
    assert branch not in git("ls-remote", "--heads", str(remote), cwd=cfg.repo)
    e.sync_remote(force=True)
    assert branch in git("ls-remote", "--heads", str(remote), cwd=cfg.repo)


def test_stop_runs_interrupts_and_pauses(cfg):
    from koi.runners import RunState

    class Busy(FakeRunner):
        stopped = []

        def poll(self, handle, workdir):
            return RunState(True, None)

        def stop(self, handle):
            self.stopped.append(handle)

    store = Store(cfg.db_path)
    e = Engine(cfg, runner=Busy(happy_agent), budget=FixedBudget(),
               notifier=lambda *a, **k: store.event("notice", a[0]), store=store)
    t = e.board.create("Long job")
    e.tick()
    assert e.store.active_runs()
    assert e.stop_runs() == 1
    assert e.runner.stopped
    assert e.store.runs(t.id)[0]["status"] == "interrupted"
    assert e.store.get("paused") == "1"
    assert e.stop_runs() == 0
