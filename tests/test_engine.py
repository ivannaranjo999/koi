"""Engine core: pipeline, pauses, budget, stop."""

import datetime as dt

from koi import fixed_values
from koi.board import Board
from koi.engine import Engine
from koi.store import Store

from conftest import FakeRunner, git, write_result
from engine_helpers import FixedBudget, _planned, happy_agent, make_engine, run_until_quiet  # noqa: F401 (re-exported)


def test_goal_goes_all_the_way_to_ready_to_merge(cfg):
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Add feature")
    run_until_quiet(e)
    t = e.board.get(t.id)
    assert t.status == "ready_to_merge"
    assert [r for r, _ in e.runner.started] == ["builder", "reviewer"]
    branch = t.meta["branch"]
    assert git("show", f"{branch}:feature.py", cwd=cfg.repo).startswith("print('hi')")
    assert [p.name for p in e.board.handoffs(t.id)] == ["01-builder.md", "02-coordinator.md", "03-reviewer.md"]  # 02: proof
    assert e.store.cost_for_ticket(t.id) > 0
    # human merges -> done
    git("merge", "-q", "--no-ff", "-m", "merge", branch, cwd=cfg.repo)
    e.sync_remote(force=True)
    assert e.board.get(t.id).status == "done"


def test_repeated_failures_escalate_to_human(cfg):
    def broken(role, spec):
        (spec.workdir / "out" / "stream.jsonl").write_text(""); (spec.workdir / "out" / "exit_code").write_text("1")  # crashed, no result

    e = make_engine(cfg, broken)
    t = e.board.create("Doomed")
    run_until_quiet(e, 5)
    t = e.board.get(t.id)
    assert t.status == "needs_human"
    assert t.meta["return_to"] == "backlog"
    assert len(e.runner.started) == fixed_values.MAX_ATTEMPTS * (fixed_values.MAX_REPLANS + 1)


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
    assert (t.status, t.origin) == ("in_progress", "backlog") and int(t.meta.get("attempts") or 0) == 0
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
    assert text.startswith("---\nid: T-1\n") and "## Log" in text


def test_missing_login_pauses_everything_without_burning_attempts(cfg):
    def no_login(role, spec):
        write_result(spec, {}, is_error=True, text="Not logged in · Please run /login")

    e = make_engine(cfg, no_login)
    t = e.board.create("Needs login")
    e.tick()
    e.tick()
    t = e.board.get(t.id)
    assert (t.status, t.origin) == ("in_progress", "backlog") and int(t.meta.get("attempts") or 0) == 0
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
    from koi import gitcore, gitremote

    real_push = gitremote.push

    def broken_push(*a, **k):
        raise gitcore.GitError("no access yet")

    gitremote.push = broken_push
    try:
        run_until_quiet(e)
    finally:
        gitremote.push = real_push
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


def test_missing_codex_login_names_codex_not_claude(cfg):
    def no_login(role, spec):
        (spec.workdir / "out").mkdir(parents=True, exist_ok=True)
        (spec.workdir / "out" / "stream.jsonl").write_text(
            '{"type": "item.completed", "item": {"type": "agent_message", "text": "Not logged in"}}\n'
            '{"type": "turn.failed", "error": {"message": "401"}}\n')

    cfg.tool = "codex"
    e = make_engine(cfg, no_login)
    t = e.board.create("Needs login")
    e.tick()
    e.tick()
    assert e.store.runs(t.id)[0]["outcome"] == "no_credential"
    notice = [ev for ev in e.store.events() if "log in" in str(dict(ev))]
    assert notice and "codex" in str(dict(notice[0])) and "Claude" not in str(dict(notice[0]))
