"""End-to-end pipeline tests with a fake runner standing in for Claude Code."""

import datetime as dt
import json
import shutil
import pytest

from koi import gitops, ops
from koi.board import Board
from koi.budget import Gate
from koi.engine import Engine
from koi import workflow as w
from koi.store import Store

from conftest import FakeRunner, git, settle, write_result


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
        settle(engine)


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
        (spec.workdir / "out" / "stream.jsonl").write_text(""); (spec.workdir / "out" / "exit_code").write_text("1")  # crashed, no result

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
    assert e.board.get(goal.id).status == "split"
    assert e.board.split_summary(e.board.get(goal.id)) == "split → T-002, T-003 (0 of 2 done)"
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


def _programmers(e):
    return [tid for role, tid in e.runner.started if role == "programmer"]


def _parallel_cfg(cfg, n=4):
    cfg.billing.max_parallel = n
    cfg.roles["programmer"].max_parallel = n


def test_overlapping_touches_run_in_parallel(cfg):
    _parallel_cfg(cfg)
    e = make_engine(cfg, happy_agent, FixedBudget(4))
    a = e.board.create("A", status="planned", role="programmer", touches=["src/*.py"])
    b = e.board.create("B", status="planned", role="programmer", touches=["src/a.py"])
    e.tick()
    assert set(_programmers(e)) == {a.id, b.id}


def test_max_same_file_caps_in_flight_tickets(cfg):
    _parallel_cfg(cfg)
    cfg.limits.max_same_file = 2
    e = make_engine(cfg, happy_agent, FixedBudget(4))
    ts = [e.board.create(n, status="planned", role="programmer", touches=["src/a.py"]) for n in "ABC"]
    e.tick()
    assert set(_programmers(e)) == {ts[0].id, ts[1].id}
    for _ in range(40):
        e.tick()
        if ts[2].id in _programmers(e):
            break
    assert ts[2].id in _programmers(e)


def test_equal_priority_prefers_non_overlapping_but_priority_wins(cfg):
    _parallel_cfg(cfg)
    cfg.billing.max_parallel = 1
    e = make_engine(cfg, happy_agent, FixedBudget(1))
    h = e.board.create("H", status="in_progress", role="programmer", touches=["src/a.py"], branch="koi/h")
    a = e.board.create("A", status="planned", role="programmer", touches=["src/a.py"])
    b = e.board.create("B", status="planned", role="programmer", touches=["docs/x.md"])
    assert [t.id for t, _ in e.candidates() if t.id != h.id][0] == b.id
    e.board.update(a.id, priority=1)
    assert [t.id for t, _ in e.candidates() if t.id != h.id][0] == a.id


def test_bug_ticket_scheduled_before_priority_1_feature(cfg):
    _parallel_cfg(cfg)
    cfg.billing.max_parallel = 1
    e = make_engine(cfg, happy_agent, FixedBudget(1))
    feat = e.board.create("Feat", status="planned", role="programmer", priority=1)
    bug = e.board.create("Bug", status="planned", role="programmer", priority=3, kind="bug")
    assert [t.id for t, _ in e.candidates()][0] == bug.id


def test_bug_p5_scheduled_before_feature_p1(cfg):
    _parallel_cfg(cfg)
    cfg.billing.max_parallel = 1
    e = make_engine(cfg, happy_agent, FixedBudget(1))
    e.board.create("Feat", status="planned", role="programmer", priority=1)
    bug = e.board.create("Bug", status="planned", role="programmer", priority=5, kind="bug")
    assert [t.id for t, _ in e.candidates()][0] == bug.id


def test_union_file_touches_never_overlap(cfg):
    _parallel_cfg(cfg)
    cfg.limits.max_same_file = 1
    e = make_engine(cfg, happy_agent, FixedBudget(4))
    a = e.board.create("A", status="planned", role="programmer", touches=["CHANGELOG.md"])
    b = e.board.create("B", status="planned", role="programmer", touches=["CHANGELOG.md"])
    e.tick()
    assert set(_programmers(e)) == {a.id, b.id}


def test_shares_with_lists_in_flight_overlaps(cfg):
    e = make_engine(cfg, happy_agent)
    h = e.board.create("H", status="in_progress", role="programmer", touches=["src/a.py"], branch="koi/h")
    t = e.board.create("T", status="planned", role="programmer", touches=["src/*.py", "x.md"])
    assert ops.shares_with(cfg.repo, e.board.tickets(), t) == {h.id: ["src/*.py"]}
    assert ops.shares_lines(cfg.repo, e.board.tickets(), t) == [f"shares src/*.py with {h.id} (will merge)"]
    assert f"shares src/*.py with {h.id} (will merge)" in ops.show_text(cfg, e.board, e.store, t.id)


def test_plan_queue_priority_1_2_skips_plan_ahead():
    from types import SimpleNamespace as N
    def tk(i, p):
        return N(id=f"T-{i:03}", number=i, priority=p, status="backlog", meta={}, depends_on=[])
    ts = [tk(1, 3), tk(2, 3), tk(3, 2), tk(4, 1)]
    allowed, waiting = ops.plan_queue(ts, set(), 1)
    assert [t.id for t in allowed] == ["T-004", "T-003"]
    assert [t.id for t in waiting] == ["T-001", "T-002"]


def test_non_overlapping_and_untouched_tickets_run_in_parallel(cfg):
    cfg.billing.max_parallel = 3
    cfg.roles["programmer"].max_parallel = 3
    e = make_engine(cfg, happy_agent, FixedBudget(3))
    a = e.board.create("A", status="planned", role="programmer", touches=["src/a.py"])
    b = e.board.create("B", status="planned", role="programmer", touches=["docs/*.md"])
    c = e.board.create("C", status="planned", role="programmer")
    e.tick()
    assert set(_programmers(e)) == {a.id, b.id, c.id}


def test_touches_from_split_and_planner_result(cfg):
    def agent(role, spec):
        if role == "planner":
            out = spec.workdir / "out"
            if spec.ticket_id == "T-001":
                (out / "tickets").mkdir(parents=True, exist_ok=True)
                (out / "tickets" / "01-x.md").write_text("---\ntitle: X\ntouches: [src/x.py]\n---\n## Goal\n")
                write_result(spec, {"status": "success", "summary": "split"}, "split\n")
            else:
                write_result(spec, {"status": "success", "touches": ["a/*.py", " "], "summary": "plan"}, "plan\n")
    e = make_engine(cfg, agent)
    e.board.create("Big")
    e.tick(); e.tick()
    assert e.board.get("T-002").touches == ["src/x.py"]
    e.board.create("Small")
    e.tick(); e.tick()
    assert e.board.get("T-003").touches == ["a/*.py"]


def test_sync_sends_conflicting_branch_back_to_programmer(cfg):
    e = make_engine(cfg, happy_agent)
    ok = e.board.create("Ok")
    run_until_quiet(e)
    assert e.board.get(ok.id).status == "ready_to_merge"
    cfg.git.auto_merge = False
    branch = e.board.get(ok.id).meta["branch"]
    if gitops.merges_cleanly(cfg.repo, branch, "refs/heads/main") is None:
        pytest.skip("git merge-tree --write-tree needs git >= 2.38")
    e.sync_remote(force=True)
    assert e.board.get(ok.id).status == "ready_to_merge"  # clean: unchanged
    (cfg.repo / "feature.py").write_text("print('other')\n")
    git("add", ".", cwd=cfg.repo)
    git("commit", "-q", "-m", "main change", cwd=cfg.repo)
    e.sync_remote(force=True)
    t = e.board.get(ok.id)
    assert t.status == "in_progress"
    assert "rebase onto main" in t.text()


def test_publish_reuses_existing_pr(cfg, monkeypatch):
    e = make_engine(cfg, happy_agent)
    cfg.git.push = True
    cfg.git.open_pr = True
    t = e.board.create("P", pr="https://example/pr/1", branch="koi/x")
    t = e.board.get(t.id)
    calls = []
    monkeypatch.setenv("GITHUB_TOKEN", "x")
    monkeypatch.setattr(gitops, "has_remote", lambda *a: True)
    monkeypatch.setattr(gitops, "push", lambda *a: calls.append("push"))
    monkeypatch.setattr(gitops, "github_slug", lambda *a: "o/r")
    monkeypatch.setattr(gitops, "open_pr", lambda *a: calls.append("pr") or "new")
    e.publish(t)
    assert calls == ["push"]


# ---- T-009: runs lost to a reboot are interrupted, not failed
def _lost_engine(cfg, write_exit=None, write_res=False):
    def agent(role, spec):
        if role == "programmer":
            (spec.workdir / "repo" / "wip.py").write_text("x = 1\n")
        if write_res:
            write_result(spec, {"status": "success", "summary": "ok"})
        if write_exit is not None:
            (spec.workdir / "out" / "exit_code").write_text(str(write_exit))

    e = make_engine(cfg, agent)
    return e


def _planned(e):
    t = e.board.create("Job")
    e.board.update(t.id, status="planned", role="programmer")
    return t


def test_lost_run_is_interrupted_and_work_kept(cfg):
    e = _lost_engine(cfg)
    t = _planned(e)
    e.tick()  # start
    e.tick()  # finish: no exit_code, no result
    run = e.store.runs(t.id)[-1]
    assert (run["status"], run["outcome"]) == ("interrupted", "host_restart")
    t = e.board.get(t.id)
    assert int(t.meta.get("attempts") or 0) == 0
    assert e.store.get("paused") != "1" and e.paused_until() is None
    assert "wip.py" in git("ls-tree", "-r", "--name-only", t.meta["branch"], cwd=cfg.repo)


def test_exit_code_without_result_still_fails(cfg):
    e = _lost_engine(cfg, write_exit=1)
    t = _planned(e)
    e.tick()
    e.tick()
    assert e.store.runs(t.id)[-1]["status"] == "failed"
    assert int(e.board.get(t.id).meta.get("attempts") or 0) == 1


def test_result_without_exit_code_is_not_lost(cfg):
    e = _lost_engine(cfg, write_res=True)
    t = _planned(e)
    e.tick()
    e.tick()
    assert e.store.runs(t.id)[-1]["outcome"] != "host_restart"


def test_repeated_host_restarts_are_an_infra_failure_not_an_attempt(cfg):
    e = _lost_engine(cfg)
    t = _planned(e)
    for _ in range(10):
        e.tick()
    outcomes = [r["outcome"] for r in reversed(e.store.runs(t.id))]
    assert outcomes[:3] == ["host_restart"] * 3
    assert outcomes[3] == "host_restart"  # still the machine's fault (T-335): no attempt, no escalation
    assert [r["status"] for r in reversed(e.store.runs(t.id))][3] == "failed"
    assert not e.board.get(t.id).meta.get("attempts")


def test_local_runner_ignores_reused_pid(tmp_path, monkeypatch):
    import os
    from koi.runners.local import LocalRunner

    r = LocalRunner()
    monkeypatch.setattr(os, "waitpid", lambda *a: (_ for _ in ()).throw(ChildProcessError()))
    monkeypatch.setattr(os, "kill", lambda *a: None)
    monkeypatch.setattr(LocalRunner, "_cmdline", staticmethod(lambda pid: "/usr/bin/vim x"))
    assert r.poll("pid:4242", tmp_path).running is False
    monkeypatch.setattr(LocalRunner, "_cmdline", staticmethod(lambda pid: "bash /x/ctx/run.sh"))
    assert r.poll("pid:4242", tmp_path).running is True


def test_build_roles_run_in_sequence_before_review(cfg):
    def agent(role, spec):
        if role == "planner":
            write_result(spec, {"status": "success", "build_roles": ["programmer", "uiux", "bogus", "uiux"],
                                "summary": "plan"}, "plan\n")
        elif role == "uiux":
            assert "02-programmer.md" in [p.name for p in (spec.workdir / "ctx" / "handoffs").glob("*.md")]
            repo = spec.workdir / "repo"
            (repo / "ui.css").write_text("a{}\n")
            git("add", ".", cwd=repo)
            git("commit", "-q", "-m", f"{spec.ticket_id}: ui", cwd=repo)
            write_result(spec, {"status": "success", "summary": "ui"}, "# ui\n")
        else:
            happy_agent(role, spec)
    e = make_engine(cfg, agent)
    t = e.board.create("Mixed")
    e.tick(); e.tick()
    t = e.board.get(t.id)
    assert (t.role, t.meta["then_roles"]) == ("programmer", ["uiux"])
    run_until_quiet(e)
    assert [r for r, _ in e.runner.started] == ["planner", "programmer", "uiux", "reviewer", "tester"]
    assert e.board.get(t.id).status == "ready_to_merge"


def test_no_build_roles_is_unchanged_and_import_honours_then(cfg):
    def agent(role, spec):
        if role == "planner" and spec.ticket_id == "T-001":
            out = spec.workdir / "out"
            (out / "tickets").mkdir(parents=True, exist_ok=True)
            (out / "tickets" / "01-x.md").write_text("---\ntitle: X\nthen: [uiux, nope]\n---\n## Goal\n")
            write_result(spec, {"status": "success", "summary": "split"}, "split\n")
        else:
            happy_agent(role, spec)
    e = make_engine(cfg, agent)
    e.board.create("Big")
    e.tick(); e.tick()
    assert e.board.get("T-002").meta["then_roles"] == ["uiux"]
    e.board.create("Plain")
    e.tick(); e.tick()
    t = e.board.get("T-003")
    assert t.role == "programmer" and not t.meta.get("then_roles")


def test_bounce_log_names_actual_role(cfg):
    e = make_engine(cfg, happy_agent)
    t = e.board.create("X", status="review", role="uiux")
    e.board.update(t.id, branch="b")
    e._bounce(e.board.get(t.id), "reviewer requested changes")
    assert "back to the uiux" in e.board.get(t.id).body


# ------------------------------------------------------------------ project brain
BRIEF = "---\nupdated: 2026-12-08\n---\n# Brief\nA test project. See [[Map]].\n"


def test_brain_notes_are_staged_and_applied_only_after_merge(cfg):
    brain_dir = cfg.brain_dir
    brain_dir.mkdir()
    (brain_dir / "Brief.md").write_text("---\nupdated: 2026-01-01\n---\nold brief\n")
    (brain_dir / "Map - Engine.md").write_text("---\nupdated: 2026-01-01\n---\nengine map\n")
    seen = {}

    def agent(role, spec):
        seen[role] = sorted(p.name for p in (spec.workdir / "ctx" / "brain").iterdir())
        assert "ctx/brain/ first" in (spec.workdir / "ctx" / "prompt.md").read_text()
        if role == "programmer":
            (spec.workdir / "out" / "brain" / "Brief.md").write_text(BRIEF)
            (spec.workdir / "out" / "brain" / "Notes.md").write_text(BRIEF)  # not an allowed name
        happy_agent(role, spec)

    e = make_engine(cfg, agent)
    t = e.board.create("Add feature", brain_areas=["Engine", "Missing"])
    run_until_quiet(e)
    t = e.board.get(t.id)
    assert t.status == "ready_to_merge"
    assert seen["programmer"] == ["Brief.md", "Map - Engine.md"]
    assert (cfg.brain_pending_dir / t.id / "Brief.md").read_text() == BRIEF
    assert not (cfg.brain_pending_dir / t.id / "Notes.md").exists()
    assert "old brief" in (brain_dir / "Brief.md").read_text()  # unchanged until merged
    assert any("Notes.md" in ev["message"] for ev in e.store.events(100) if ev["kind"] == "brain_rejected")

    assert e.merge(t)
    assert e.board.get(t.id).status == "done"
    assert [r["kind"] for r in e.store.resolutions(ticket_id=t.id)] == ["none"]  # clean merge recorded (T-070)
    assert (brain_dir / "Brief.md").read_text() == BRIEF
    assert not (cfg.brain_pending_dir / t.id).exists()
    log = (brain_dir / "Log.md").read_text()
    assert f"[[{t.id}]] Add feature" in log


def test_staged_notes_reach_reviewer_and_rerun_but_not_other_tickets(cfg):
    seen = {}
    bounced = []

    def agent(role, spec):
        staged = spec.workdir / "ctx" / "brain-staged"
        prompt = (spec.workdir / "ctx" / "prompt.md").read_text()
        seen.setdefault(role, []).append((sorted(p.name for p in staged.iterdir()) if staged.is_dir() else None,
                                          "ctx/brain-staged/" in prompt))
        if role == "programmer" and not bounced:
            (spec.workdir / "out" / "brain" / "Brief.md").write_text(BRIEF)
        if role == "reviewer" and not bounced:
            assert (staged / "Brief.md").read_text() == BRIEF
            bounced.append(True)
            write_result(spec, {"status": "success", "verdict": "changes_requested", "summary": "more"})
            return
        happy_agent(role, spec)

    e = make_engine(cfg, agent)
    t = e.board.create("Add feature")
    run_until_quiet(e)
    assert e.board.get(t.id).status == "ready_to_merge"
    assert seen["reviewer"][0] == (["Brief.md"], True)  # reviewer: staged notes, named in the prompt
    assert seen["programmer"][0] == (None, False)  # first run: nothing staged yet
    assert seen["programmer"][1] == (["Brief.md"], True)  # re-run after the bounce sees the earlier notes
    assert (cfg.brain_pending_dir / t.id / "Brief.md").read_text() == BRIEF  # still staged, not applied
    assert not (cfg.brain_dir / "Brief.md").exists()


def test_no_staged_notes_means_no_brain_staged_dir_or_prompt_line(cfg):
    def agent(role, spec):
        assert not (spec.workdir / "ctx" / "brain-staged").exists()
        assert "ctx/brain-staged" not in (spec.workdir / "ctx" / "prompt.md").read_text()
        happy_agent(role, spec)

    e = make_engine(cfg, agent)
    t = e.board.create("Add feature")
    run_until_quiet(e)
    assert e.board.get(t.id).status == "ready_to_merge"


def test_staged_copy_failure_only_logs_and_run_goes_on(cfg, monkeypatch):
    from koi import brain

    def boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(brain, "copy_staged", boom)
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Add feature")
    run_until_quiet(e)
    assert e.board.get(t.id).status == "ready_to_merge"
    assert any(ev["kind"] == "brain_error" and "staged" in ev["message"] for ev in e.store.events(100))


def test_brain_failure_never_blocks_merge(cfg, monkeypatch):
    from koi import brain

    def boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(brain, "after_merge", boom)
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Add feature")
    run_until_quiet(e)
    assert e.merge(e.board.get(t.id))
    assert e.board.get(t.id).status == "done"


def test_brain_disabled_adds_nothing(cfg):
    cfg.brain.enabled = False
    cfg.brain_dir.mkdir()
    (cfg.brain_dir / "Brief.md").write_text(BRIEF)

    def agent(role, spec):
        assert not (spec.workdir / "ctx" / "brain").exists()
        assert not (spec.workdir / "ctx" / "brain-staged").exists()
        assert "ctx/brain" not in (spec.workdir / "ctx" / "prompt.md").read_text()
        happy_agent(role, spec)

    e = make_engine(cfg, agent)
    t = e.board.create("Add feature")
    (cfg.brain_pending_dir / t.id).mkdir(parents=True)  # even with notes staged, nothing is copied
    (cfg.brain_pending_dir / t.id / "Brief.md").write_text(BRIEF)
    run_until_quiet(e)
    assert e.merge(e.board.get(t.id))
    assert not (cfg.brain_dir / "Log.md").exists()


def test_planner_brain_areas_land_in_meta_and_drive_assemble(cfg):
    (cfg.brain_dir).mkdir()
    (cfg.brain_dir / "Brief.md").write_text("---\nupdated: 2026-01-01\n---\nb\n")
    for a in ("Engine", "Board"):
        (cfg.brain_dir / f"Map - {a}.md").write_text(f"---\nupdated: 2026-01-01\n---\n{a}\n")
    seen = {}

    def agent(role, spec):
        brain = spec.workdir / "ctx" / "brain"
        seen[role] = sorted(p.name for p in brain.iterdir()) if brain.exists() else []
        if role == "planner":
            write_result(spec, {"status": "success", "next_role": "programmer", "summary": "plan",
                                "brain_areas": ["Board", "../evil", "Board", 5, {"x": 1}]}, "# plan\n")
        else:
            happy_agent(role, spec)

    e = make_engine(cfg, agent)
    t = e.board.create("Add feature")
    run_until_quiet(e)
    assert e.board.get(t.id).meta["brain_areas"] == ["Board", "5"]
    assert seen["programmer"] == ["Brief.md", "Map - Board.md"]


def test_split_ticket_keeps_brain_areas(cfg):
    def agent(role, spec):
        if role == "planner":
            (spec.workdir / "out" / "tickets" / "01-a.md").write_text(
                "---\ntitle: A\nbrain_areas: [Engine, 'a/b']\n---\n## Goal\nx\n")
            write_result(spec, {"status": "success", "summary": "split"}, "# split\n")
        else:
            happy_agent(role, spec)

    e = make_engine(cfg, agent)
    t = e.board.create("Big")
    run_until_quiet(e)
    kids = [x for x in e.board.tickets() if x.meta.get("parent") == t.id]
    assert kids and kids[0].meta["brain_areas"] == ["Engine"]


def test_planner_prompt_flags_missing_brain_only(cfg):
    prompts_seen = {}

    def agent(role, spec):
        prompts_seen.setdefault(role, (spec.workdir / "ctx" / "prompt.md").read_text())
        happy_agent(role, spec)

    e = make_engine(cfg, agent)
    e.board.create("Add feature")
    run_until_quiet(e)
    assert "no brain yet" in prompts_seen["planner"]
    assert "no brain yet" not in prompts_seen["programmer"]

    cfg.brain_dir.mkdir()
    (cfg.brain_dir / "Brief.md").write_text("---\nupdated: 2026-01-01\n---\nb\n")
    prompts_seen.clear()
    e.board.create("Another")
    run_until_quiet(e)
    assert "no brain yet" not in prompts_seen["planner"]

    cfg.brain.enabled = False
    (cfg.brain_dir / "Brief.md").unlink()
    prompts_seen.clear()
    e.board.create("Third")
    run_until_quiet(e)
    assert "no brain yet" not in prompts_seen["planner"]


def test_planner_large_coding_ticket_is_stored_as_medium(cfg):
    def agent(role, spec):
        if role == "planner":
            write_result(spec, {"status": "success", "next_role": "programmer", "complexity": "large",
                                "summary": "plan"}, "# plan\n")
        else:
            happy_agent(role, spec)

    e = make_engine(cfg, agent)
    t = e.board.create("Big idea")
    e.tick()  # start planner
    e.tick()  # collect result
    assert e.board.get(t.id).meta["complexity"] == "medium"


def test_split_children_large_is_clamped_small_and_medium_kept(cfg):
    def splitter(role, spec):
        if role == "planner":
            d = spec.workdir / "out" / "tickets"
            (d / "01-big.md").write_text("---\ntitle: Huge\nrole: programmer\ncomplexity: large\n---\n## Plan\nx\n")
            (d / "02-ui.md").write_text("---\ntitle: Screen\nrole: uiux\ncomplexity: medium\n---\n## Plan\ny\n")
            (d / "03-tiny.md").write_text("---\ntitle: Tiny\nrole: programmer\ncomplexity: small\n---\n## Plan\nz\n")
            write_result(spec, {"status": "success", "summary": "split"})

    e = make_engine(cfg, splitter)
    goal = e.board.create("Big goal")
    e.tick()
    e.tick()
    assert e.board.get(goal.id).status == "split"
    got = {x.title: x.meta["complexity"] for x in e.board.tickets() if x.meta.get("parent") == goal.id}
    assert got == {"Huge": "medium", "Screen": "medium", "Tiny": "small"}


def test_planner_ticket_inherited_large_is_clamped(cfg):
    def agent(role, spec):
        if role == "planner":
            write_result(spec, {"status": "success", "next_role": "programmer", "summary": "plan"}, "# plan\n")
        else:
            happy_agent(role, spec)

    e = make_engine(cfg, agent)
    t = e.board.create("Rated large by a human", complexity="large")
    e.tick()
    e.tick()
    assert e.board.get(t.id).meta["complexity"] == "medium"


def test_every_role_prompt_mentions_the_brain():
    from koi import prompts
    for role in ("planner", "programmer", "uiux", "reviewer", "tester"):
        text = prompts.system_prompt(role)
        assert "ctx/brain" in text
        assert "Brief.md" in text
    assert "stale map rows" in prompts.system_prompt("reviewer")
    assert "ctx/brain-staged/" in prompts.system_prompt("reviewer")
    for role in ("programmer", "uiux", "tester"):
        assert "ctx/brain-staged/" in prompts.system_prompt(role)
    assert "brain_areas" in prompts.system_prompt("planner")


# ------------------------------------------------------- just-in-time planning
def _plan_only(cfg, n=8, plan_ahead=1):
    cfg.limits.plan_ahead = plan_ahead
    cfg.roles["programmer"].max_parallel = 0  # keep planned tickets planned
    e = make_engine(cfg, happy_agent)
    for i in range(n):
        e.board.create(f"Idea {i}", status="backlog", priority=3 if i != 5 else 1)
    return e


def _planners(e):
    return [tid for role, tid in e.runner.started if role == "planner"]


def test_plan_ahead_one_plans_a_single_ticket_until_it_starts(cfg):
    e = _plan_only(cfg)
    run_until_quiet(e, 5)
    assert _planners(e) == ["T-006"]  # priority 1 first
    assert e.board.get("T-006").status == "planned"
    e.board.update("T-006", status="in_progress")  # a programmer started on it
    run_until_quiet(e, 3)
    assert _planners(e) == ["T-006", "T-001"]  # then by age
    run_until_quiet(e, 3)
    assert len(_planners(e)) == 2


def test_plan_ahead_three_and_split_children_take_slots(cfg):
    e = _plan_only(cfg, plan_ahead=3)
    run_until_quiet(e, 5)
    assert _planners(e) == ["T-006", "T-001", "T-002"]


def test_planned_split_child_holds_a_slot(cfg):
    e = _plan_only(cfg, n=3, plan_ahead=2)
    e.board.create("Child", status="planned", role="programmer", parent="T-001")
    run_until_quiet(e, 3)
    assert len(_planners(e)) == 1


def test_replans_are_not_limited(cfg):
    e = _plan_only(cfg, n=2)
    run_until_quiet(e, 3)
    assert _planners(e) == ["T-001"]
    e.board.create("Stuck", status="backlog", replans=1)
    run_until_quiet(e, 3)
    assert "T-003" in _planners(e) and "T-002" not in _planners(e)


def test_status_marks_tickets_waiting_to_be_planned(cfg):
    from koi import ops
    e = _plan_only(cfg, n=3)
    run_until_quiet(e, 3)
    text = ops.status_text(cfg, e.store, e.board, True)
    assert text.count("waiting to be planned") == 2
    assert "T-001" in text and "T-001 [Ready]" in text


def test_sensitive_risk_floors_every_role_at_medium(cfg):
    e = make_engine(cfg, lambda r, s: None)
    t = e.board.create("Runner", complexity="small", risk="sensitive")
    n = e.board.create("Docs", complexity="small")
    for role in ("planner", "programmer", "reviewer", "tester"):
        assert e.model_for(t, role) == cfg.models.medium
    assert e.model_for(n, "programmer") == cfg.models.small
    cfg.models.routing["reviewer"] = {"small": "small", "medium": "small", "large": "small"}
    assert e.model_for(t, "reviewer") == cfg.models.medium
    fixed = e.board.create("Pinned", complexity="small", risk="sensitive", model="claude-x")
    assert e.model_for(fixed, "reviewer") == "claude-x"


def test_replan_keeps_escalated_tier(cfg):
    e = make_engine(cfg, lambda r, s: None)
    t = e.board.create("Big", complexity="small")
    e.board.update(t.id, attempts=4, role="programmer")
    t = e.board.get(t.id)
    assert e.model_for(t, "programmer") == cfg.models.large
    e._replan(t, "stuck")
    t = e.board.get(t.id)
    assert t.meta["min_tiers"] == {"programmer": "large"} and t.meta["attempts"] == 0
    e._after_planner(t, {"status": "success", "complexity": "small"}, cfg.runs_dir)
    t = e.board.get(t.id)
    assert t.meta["complexity"] == "small"
    assert e.model_for(t, "programmer") == cfg.models.large
    assert e.model_for(t, "reviewer") == cfg.models.small  # only the failing role keeps its floor (T-290)


def test_risk_from_planner_result_is_sticky_and_validated(cfg):
    e = make_engine(cfg, lambda r, s: None)
    t = e.board.create("X")
    e._after_planner(e.board.get(t.id), {"status": "success", "risk": "sensitive"}, cfg.runs_dir)
    assert e.board.get(t.id).meta["risk"] == "sensitive"
    e._after_planner(e.board.get(t.id), {"status": "success", "risk": "bogus"}, cfg.runs_dir)
    assert e.board.get(t.id).meta["risk"] == "sensitive"
    e._after_planner(e.board.get(t.id), {"status": "success", "risk": "normal"}, cfg.runs_dir)
    assert e.board.get(t.id).meta["risk"] == "normal"


def test_split_children_inherit_or_set_risk(cfg, tmp_path):
    e = make_engine(cfg, lambda r, s: None)
    parent = e.board.create("P", risk="sensitive")
    d = tmp_path / "tk"; d.mkdir()
    (d / "01-a.md").write_text("---\ntitle: A\n---\nbody\n")
    (d / "02-b.md").write_text("---\ntitle: B\nrisk: normal\n---\nbody\n")
    ids = e._import_tickets(e.board.get(parent.id), sorted(d.glob("*.md")))
    assert e.board.get(ids[0]).meta["risk"] == "sensitive"
    assert e.board.get(ids[1]).meta["risk"] == "normal"


def test_split_children_inherit_parent_priority_by_default(cfg, tmp_path):
    e = make_engine(cfg, lambda r, s: None)
    parent = e.board.create("P", priority=3)
    d = tmp_path / "tk"; d.mkdir()
    (d / "01-a.md").write_text("---\ntitle: A\npriority: 1\n---\nbody\n")  # planner value without a reason: ignored
    (d / "02-b.md").write_text("---\ntitle: B\n---\nbody\n")
    ids = e._import_tickets(e.board.get(parent.id), sorted(d.glob("*.md")))
    assert [e.board.get(i).priority for i in ids] == [3, 3]
    assert "priority" not in e.board.get(ids[0]).body


def test_split_child_keeps_planner_priority_with_reason_and_logs_it(cfg, tmp_path):
    e = make_engine(cfg, lambda r, s: None)
    parent = e.board.create("P", priority=3)
    d = tmp_path / "tk"; d.mkdir()
    (d / "01-a.md").write_text("---\ntitle: A\npriority: 1\npriority_reason: other parts need it\n---\nbody\n")
    (d / "02-b.md").write_text("---\ntitle: B\npriority: 5\npriority_reason: \"  \"\n---\nbody\n")  # blank reason
    (d / "03-c.md").write_text("---\ntitle: C\npriority: 9\npriority_reason: nonsense\n---\nbody\n")  # out of range
    ids = e._import_tickets(e.board.get(parent.id), sorted(d.glob("*.md")))
    a, b, c = (e.board.get(i) for i in ids)
    assert a.priority == 1
    assert "planner: priority 1 (parent P3): other parts need it" in a.body
    assert b.priority == 3 and "planner:" not in b.body
    assert c.priority == 3


def test_split_child_priority_helper_edge_cases():
    from koi.engine import _child_priority
    from pathlib import Path
    from koi.board import Ticket
    parent = Ticket(path=Path("T-001.md"), meta={"id": "T-001", "priority": 2}, body="")
    assert _child_priority({}, parent) == (2, None)
    assert _child_priority({"priority": "4", "priority_reason": "x"}, parent)[0] == 4
    assert _child_priority({"priority": "junk", "priority_reason": "x"}, parent) == (2, None)
    assert _child_priority({"priority": 0, "priority_reason": "x"}, parent) == (2, None)
    assert _child_priority({"priority": 5, "priority_reason": "  x  "}, parent)[0] == 5


def test_commits_are_authored_by_plain_koi_for_every_role(cfg):
    cfg.git.commit_identity = "koi-author"  # the pre-T-208 behaviour
    specs = []

    def agent(role, spec):
        specs.append(spec)
        happy_agent(role, spec)

    e = make_engine(cfg, agent)
    e.board.create("Add feature")
    run_until_quiet(e)
    assert {s.role for s in specs} >= {"planner", "programmer", "reviewer", "tester"}
    for s in specs:
        assert s.env["GIT_AUTHOR_NAME"] == "koi", s.role
        assert s.env["GIT_COMMITTER_NAME"] == "koi", s.role
        assert s.env["GIT_AUTHOR_EMAIL"] == "koi@localhost"
        assert s.env["GIT_COMMITTER_EMAIL"] == "koi@localhost"
        assert s.env["KOI_ROLE"] == s.role  # the role is still recorded, just not in the commit name


def test_brain_not_updated_event_when_coding_run_stages_nothing(cfg):
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Add feature")
    run_until_quiet(e)
    assert e.board.get(t.id).status == "ready_to_merge"  # a warning, never a block
    ev = [x for x in e.store.events(200) if x["kind"] == "brain_not_updated"]
    assert len(ev) == 1 and "programmer" in ev[0]["message"]


def test_no_brain_not_updated_event_when_notes_staged(cfg):
    def agent(role, spec):
        if role == "programmer":
            (spec.workdir / "out" / "brain" / "Brief.md").write_text(BRIEF)
        happy_agent(role, spec)

    e = make_engine(cfg, agent)
    e.board.create("Add feature")
    run_until_quiet(e)
    assert not [x for x in e.store.events(200) if x["kind"] == "brain_not_updated"]


def test_brain_warning_after_merge_for_broken_links_and_big_notes(cfg):
    def agent(role, spec):
        if role == "programmer":
            (spec.workdir / "out" / "brain" / "Brief.md").write_text(
                "---\nupdated: 2026-12-08\n---\n[[Map - Gone]] [[T-001]]\n" + "line\n" * 50)
        happy_agent(role, spec)

    e = make_engine(cfg, agent)
    t = e.board.create("Add feature")
    run_until_quiet(e)
    assert e.merge(e.board.get(t.id))
    assert e.board.get(t.id).status == "done"  # warnings never block the merge
    ev = [x for x in e.store.events(200) if x["kind"] == "brain_warning"]
    assert len(ev) == 1
    assert "Brief: [[Map - Gone]]" in ev[0]["message"] and "T-001" not in ev[0]["message"]
    assert "Brief is near the 60-line limit" in ev[0]["message"]


def test_brain_unstage_and_partial_decisions_through_the_engine(cfg):
    pend = cfg.brain_pending_dir
    cfg.brain_dir.mkdir()
    (cfg.brain_dir / "Decisions.md").write_text("---\nupdated: 2026-01-01\n---\n- keep me\n")

    def agent(role, spec):
        out = spec.workdir / "out" / "brain"
        if role == "programmer":
            (out / "Brief.md").write_text(BRIEF)
            (out / "Decisions.md").write_text("- new line\n")
        happy_agent(role, spec)

    e = make_engine(cfg, agent)
    t = e.board.create("Add feature")
    e.stage_brain(t.id, _write_out(cfg, {"Brief.md": BRIEF, "Decisions.md": "- new line\n"}), "programmer")
    assert (pend / t.id / "Brief.md").exists()
    e.stage_brain(t.id, _write_out(cfg, {"Brief.md.delete": ""}), "programmer")
    assert not (pend / t.id / "Brief.md").exists()
    assert any(ev["kind"] == "brain_unstaged" for ev in e.store.events(100))
    e.apply_brain(e.board.get(t.id))
    text = (cfg.brain_dir / "Decisions.md").read_text()
    assert "- keep me" in text and "- new line" in text
    assert not (cfg.brain_dir / "Brief.md").exists()


def _write_out(cfg, files):
    d = cfg.dir / "tmp-out-brain"
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True)
    for k, v in files.items():
        (d / k).write_text(v)
    return d

def test_broken_ticket_is_skipped_and_notified_once(cfg):
    notes = []
    store = Store(cfg.db_path)
    e = Engine(cfg, runner=FakeRunner(happy_agent), budget=FixedBudget(),
               notifier=lambda *a, **k: notes.append((a[0], k.get("kind"))), store=store)
    e.board.ensure()
    bad = e.board.root / "T-061-bad.md"
    bad.write_text("---\nid: T-061\ntitle: a: b\n---\n\n## Goal\nx\n")
    for _ in range(3):
        e.tick()
    assert e.runner.started == []
    assert [n for n in notes if n[1] == "broken"] == [(notes[0][0], "broken")] and "T-061-bad.md" in notes[0][0]
    t = e.board.create("Real work")
    assert t.id == "T-062"
    bad.write_text("---\nid: T-061\ntitle: c: d\n---\n")  # changed, still broken
    e.tick()
    assert len([n for n in notes if n[1] == "broken"]) == 2
    bad.write_text("---\nid: T-061\ntitle: 'ok'\nstatus: done\n---\n")
    e.tick()
    assert e.store.get("broken_notified") == "[]"


def test_broken_done_ticket_does_not_break_tick_or_release_list(cfg):
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Shipped")
    e.board.update(t.id, status="done")
    e.store.set("unreleased_tickets", '["%s"]' % t.id)
    t.path.write_text(f"---\nid: {t.id}\ntitle: a: b\nstatus: done\n---\n")
    e.tick()
    assert e.unreleased_tickets() == []


def test_ticket_broken_while_agent_runs_fails_the_run(cfg):
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Fragile")
    e.tick()  # planner starts
    assert e.store.active_runs()
    t.path.write_text(f"---\nid: {t.id}\ntitle: a: b\n---\n")  # hand-broken while the agent runs
    for _ in range(3):
        e.tick()
    runs = e.store.runs(t.id)
    assert runs[0]["outcome"] == "ticket_broken" and runs[0]["status"] == "failed"
    assert not e.store.active_runs() and len(e.runner.started) == 1


def _max_turns_script(commit=True, handoff=True):
    def script(role, spec):
        repo = spec.workdir / "repo"
        if commit:
            (repo / f"w{spec.run_id}.py").write_text("x = 1\n")
            git("add", ".", cwd=repo)
            git("commit", "-q", "-m", "wip", cwd=repo)
        out = spec.workdir / "out"
        if handoff:
            (out / "handoff.md").write_text("# h\n## Done\npart\n## Not done / next step\nrest\n")
        (out / "exit_code").write_text("1")
        (out / "stream.jsonl").write_text(json.dumps(
            {"type": "result", "subtype": "error_max_turns", "is_error": True, "num_turns": 31,
             "total_cost_usd": 0.1}) + "\n")
    return script


def test_max_turns_with_handoff_and_commits_continues_without_attempt(cfg):
    e = make_engine(cfg, _max_turns_script())
    t = _planned(e)
    e.tick()
    e.tick()
    t = e.board.get(t.id)
    assert int(t.meta.get("attempts") or 0) == 0
    assert t.meta["continuations"] == 1
    assert t.status == "in_progress"
    assert e.store.runs(t.id)[-1]["outcome"] == "max_turns_continue"
    assert any("handoff" in h.read_text() or "Done" in h.read_text() for h in e.board.handoffs(t.id))


def test_max_turns_continuations_are_capped(cfg):
    e = make_engine(cfg, _max_turns_script())
    t = _planned(e)
    for _ in range(5):
        e.tick()
    outcomes = [r["outcome"] for r in reversed(e.store.runs(t.id))]
    assert outcomes[:4] == ["max_turns_continue"] * 3 + ["max_turns"]  # the fourth is a normal failure
    assert int(e.board.get(t.id).meta.get("attempts") or 0) == 1


def test_max_turns_without_handoff_still_continues_when_commits_show_progress(cfg):
    e = make_engine(cfg, _max_turns_script(handoff=False))
    t = _planned(e)
    e.tick()
    e.tick()
    t = e.board.get(t.id)
    assert int(t.meta.get("attempts") or 0) == 0 and t.meta["continuations"] == 1
    assert any(h.name.endswith("coordinator.md") or "coordinator" in h.name for h in e.board.handoffs(t.id))


def test_max_turns_without_any_progress_fails_after_two_runs(cfg):
    e = make_engine(cfg, _max_turns_script(commit=False, handoff=False))
    t = _planned(e)
    for _ in range(3):
        e.tick()
    t = e.board.get(t.id)
    outcomes = [r["outcome"] for r in reversed(e.store.runs(t.id))]
    assert outcomes[:2] == ["max_turns_continue", "max_turns"]
    assert int(t.meta.get("attempts") or 0) == 1
    assert "out of turns" in str(t.meta.get("last_failure"))


def test_max_turns_continuation_keeps_the_model_tier(cfg):
    e = make_engine(cfg, _max_turns_script())
    t = _planned(e)
    before = e.choose_model(e.board.get(t.id), "programmer")[0]
    e.tick()
    e.tick()
    t = e.board.get(t.id)
    assert t.meta["continuations"] == 1
    assert e.choose_model(t, "programmer")[0] == before
    assert any(d["kind"] == "continue" for d in e.store.decisions(t.id))


def _phased_script(phases):
    """phases: per run, 'stall' (no commit, no handoff), 'progress' (handoff, out of turns), 'pass'."""
    calls = []

    def script(role, spec):
        phase = phases[min(len(calls), len(phases) - 1)]
        calls.append(phase)
        out = spec.workdir / "out"
        if phase == "pass":
            return happy_agent(role, spec)
        if phase == "progress":
            (out / "handoff.md").write_text(f"# h\n## Done\nstep {len(calls)}\n")
        (out / "exit_code").write_text("1")
        (out / "stream.jsonl").write_text(json.dumps(
            {"type": "result", "subtype": "error_max_turns", "is_error": True, "num_turns": 31,
             "total_cost_usd": 0.1}) + "\n")
    return script


def test_max_turns_no_progress_on_branch_with_earlier_commits(cfg):
    """The branch already has commits from an earlier stage; a run that adds none and writes no handoff is
    no progress, even on its first continuation."""
    stall = _max_turns_script(commit=False, handoff=False)

    def script(role, spec):
        return happy_agent(role, spec) if role == "programmer" else stall(role, spec)

    e = make_engine(cfg, script)
    t = _planned(e)
    e.board.update(t.id, then_roles=["uiux"])
    e.tick()
    e.tick()  # programmer passes with a commit, uiux starts
    t = e.board.get(t.id)
    assert t.role == "uiux"
    e.tick()  # uiux run 1: out of turns, nothing new
    t = e.board.get(t.id)
    assert e.store.runs(t.id)[1]["outcome"] == "max_turns_continue"
    assert int(t.meta.get("stalled") or 0) == 1
    e.tick()  # uiux run 2: still nothing -> normal failure path
    t = e.board.get(t.id)
    assert e.store.runs(t.id)[1]["outcome"] == "max_turns"
    assert int(t.meta.get("attempts") or 0) == 1
    assert "without progress" in str(t.meta.get("last_failure"))


def test_progress_resets_the_stalled_counter(cfg):
    e = make_engine(cfg, _phased_script(["stall", "progress", "progress"]))
    t = _planned(e)
    for _ in range(2):
        e.tick()  # start run 1, finish it with no progress (run 2 starts)
    assert e.board.get(t.id).meta["stalled"] == 1
    e.tick()  # run 2 leaves new handoff text: progress
    t = e.board.get(t.id)
    assert t.meta["stalled"] == 0 and t.meta["continuations"] == 2
    assert int(t.meta.get("attempts") or 0) == 0


def test_a_passing_stage_resets_continuations_and_stalled(cfg):
    e = make_engine(cfg, _phased_script(["stall", "pass"]))
    t = _planned(e)
    e.tick(); e.tick()
    assert e.board.get(t.id).meta["continuations"] == 1
    e.tick(); e.tick()
    t = e.board.get(t.id)
    assert not t.meta.get("continuations") and not t.meta.get("stalled")
    assert int(t.meta.get("attempts") or 0) == 0


def test_failure_escalation_reason_and_retry_decision(cfg):
    def script(role, spec):
        if role == "programmer":
            write_result(spec, {"status": "failed", "summary": "boom"})
        else:
            happy_agent(role, spec)
    cfg.models.escalate_after = 1
    e = make_engine(cfg, script)
    t = _planned(e)
    e.tick(); e.tick()
    t = e.board.get(t.id)
    assert int(t.meta.get("attempts") or 0) == 1
    assert e.choose_model(t, "programmer")[1].startswith("escalated to opus: 1 failure of sonnet")
    assert any("-> escalated to" in (d.get("reason") or d.get("why") or str(dict(d)))
               for d in e.store.decisions(t.id) if d["kind"] == "retry")


def _write_cfg(cfg, text):
    p = cfg.config_path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    return p


def test_config_reloads_when_file_changes_and_only_then(cfg, monkeypatch):
    import os
    from koi import config as config_mod
    p = _write_cfg(cfg, f"project:\n  name: test\n  repo: {cfg.repo}\nbilling:\n  pace: even\n")
    eng = Engine(cfg, runner=FakeRunner(lambda r, s: None), budget=FixedBudget())
    loads = []
    real = config_mod.load
    monkeypatch.setattr(config_mod, "load", lambda *a, **k: (loads.append(a), real(*a, **k))[1])
    assert eng.reload_config() is False and not loads  # unchanged mtime: no load
    p.write_text(f"project:\n  name: test\n  repo: /elsewhere\nbilling:\n  pace: burst\n")
    st = p.stat()
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000))
    assert eng.reload_config() is True
    assert cfg.billing.pace == "burst" and cfg.repo != __import__("pathlib").Path("/elsewhere")
    assert eng.reload_config() is False and len(loads) == 1


def test_invalid_config_keeps_old_and_notifies_once(cfg):
    import os
    p = _write_cfg(cfg, f"project:\n  name: test\n  repo: {cfg.repo}\n")
    msgs = []
    eng = Engine(cfg, runner=FakeRunner(lambda r, s: None), budget=FixedBudget(),
                 notifier=lambda m, **k: msgs.append(m))
    p.write_text("project: [unclosed\n")
    st = p.stat()
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000))
    for _ in range(3):
        eng.tick()
    assert len([m for m in msgs if "invalid" in m]) == 1
    assert cfg.billing.pace == "even"


def _tools_by_role(e, tid):
    return {r["role"]: r["tool"] for r in reversed(e.store.runs(tid))}


def test_stage_tool_overrides_the_project_tool(cfg, fake_tool):
    wf = w.default_workflow()
    wf.get("planned").tool = "fake"  # the pick-up stage is where the programmer run starts
    cfg.workflow = wf
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Add feature")
    run_until_quiet(e)
    assert e.board.get(t.id).status == "ready_to_merge"
    assert _tools_by_role(e, t.id) == {"planner": "claude", "programmer": "fake", "reviewer": "claude",
                                       "tester": "claude"}


def test_project_tool_applies_and_a_stage_can_pin_claude(cfg, fake_tool):
    cfg.tool = "fake"
    wf = w.default_workflow()
    wf.get("planned").tool = "claude"
    cfg.workflow = wf
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Add feature")
    run_until_quiet(e)
    assert e.board.get(t.id).status == "ready_to_merge"
    assert _tools_by_role(e, t.id) == {"planner": "fake", "programmer": "claude", "reviewer": "fake",
                                       "tester": "fake"}


def test_unknown_tool_at_run_time_sends_ticket_to_needs_human(cfg):
    cfg.tool = "nope"  # config validation would reject this; a reloaded or hand-built config could still carry it
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Add feature")
    run_until_quiet(e, 3)
    t = e.board.get(t.id)
    assert t.status == "needs_human"
    assert e.runner.started == [] and e.store.runs(t.id) == []  # no run record for a run that never started
    assert any("nope" in ev["message"] for ev in e.store.events(limit=50))


def _planner_kind(kind_out):
    def agent(role, spec):
        if role == "planner":
            result = {"status": "success", "summary": "plan"}
            if kind_out is not None:
                result["kind"] = kind_out
            write_result(spec, result, "plan\n")
    return agent


@pytest.mark.parametrize("human, planned, expected", [
    ("feature", "bug", "bug"),        # the planner classifies a plain idea as a bug
    ("bug", "feature", "bug"),        # a human's bug is never downgraded
    ("feature", "chore", "chore"),
    ("feature", "epic", "feature"),   # unknown values are ignored
    ("feature", None, "feature"),     # no kind in the result: the ticket keeps its kind
])
def test_planner_kind_is_stored_unless_human_marked_bug(cfg, human, planned, expected):
    e = make_engine(cfg, _planner_kind(planned))
    e.board.create("Thing", kind=human)
    e.tick(); e.tick()  # planner runs and its result is collected
    assert e.board.get("T-001").kind == expected
    assert e.board.get("T-001").status != "backlog"


def test_split_parts_take_their_own_kind_or_the_parents(cfg):
    def splitter(role, spec):
        if role == "planner":
            d = spec.workdir / "out" / "tickets"
            d.mkdir(parents=True, exist_ok=True)
            (d / "01-fix.md").write_text("---\ntitle: Fix\nkind: bug\n---\n## Goal\nx\n")
            (d / "02-tidy.md").write_text("---\ntitle: Tidy\nkind: nonsense\n---\n## Goal\ny\n")
            write_result(spec, {"status": "success", "summary": "split", "kind": "bug"})

    e = make_engine(cfg, splitter)
    e.board.create("Chore goal", kind="chore")
    e.tick(); e.tick()
    assert e.board.get("T-002").kind == "bug"
    assert e.board.get("T-003").kind == "chore"  # unknown part kind: inherits the parent's
    assert e.board.get("T-001").kind == "chore"  # a split parent keeps its kind (the planner's kind is for one ticket)


def test_split_parent_becomes_done_when_all_children_are(cfg):
    e = make_engine(cfg, lambda role, spec: None)
    parent = e.board.create("Big", status="split")
    a = e.board.create("A", status="done", parent=parent.id)
    b = e.board.create("B", status="needs_human", parent=parent.id)
    e.schedule()
    assert e.board.get(parent.id).status == "split"  # a child in needs_human keeps it open
    assert e.project_state()[0] != "idle"
    e.board.update(b.id, status="done")
    e.schedule()
    assert e.board.get(parent.id).status == "done"
    n = e.board.get(parent.id).text().count("is done")
    e.schedule()
    assert e.board.get(parent.id).text().count("is done") == n  # once


def test_old_done_split_parent_untouched_and_split_never_scheduled(cfg):
    e = make_engine(cfg, lambda role, spec: None)
    old = e.board.create("Old parent", status="done")
    e.board.create("Kid", status="done", parent=old.id)
    sp = e.board.create("Split", status="split")
    e.board.create("Kid2", status="needs_human", parent=sp.id)
    e.schedule()
    assert e.board.get(old.id).status == "done"
    assert [t for _, t in e.runner.started if t == sp.id] == []


def test_priority_before_stage_for_non_bug_tickets(cfg):
    _parallel_cfg(cfg)
    cfg.billing.max_parallel = 1
    e = make_engine(cfg, happy_agent, FixedBudget(1))
    e.board.create("Testing p4", status="testing", role="tester", priority=4, branch="koi/t")
    ready = e.board.create("Ready p1", status="planned", role="programmer", priority=1)
    assert [t.id for t, _ in e.candidates()][0] == ready.id


def test_same_priority_closer_to_done_first(cfg):
    _parallel_cfg(cfg)
    e = make_engine(cfg, happy_agent, FixedBudget(4))
    early = e.board.create("Early", status="in_progress", role="programmer", priority=3, branch="koi/e")
    mid = e.board.create("Mid", status="review", role="reviewer", priority=3, branch="koi/m")
    late = e.board.create("Late", status="testing", role="tester", priority=3, branch="koi/l")
    order = [t.id for t, _ in e.candidates()]
    assert order.index(late.id) < order.index(mid.id) < order.index(early.id)


def test_same_priority_testing_before_planned(cfg):
    _parallel_cfg(cfg)
    cfg.billing.max_parallel = 1
    e = make_engine(cfg, happy_agent, FixedBudget(1))
    e.board.create("Ready", status="planned", role="programmer", priority=2)
    testing = e.board.create("Testing", status="testing", role="tester", priority=2, branch="koi/t")
    assert [t.id for t, _ in e.candidates()][0] == testing.id


def test_backlog_and_planned_stay_priority_ordered(cfg):
    _parallel_cfg(cfg)
    cfg.roles["planner"].max_parallel = 4
    cfg.limits.plan_ahead = 5  # the planned ticket must not keep the priority-3 idea waiting
    e = make_engine(cfg, happy_agent, FixedBudget(4))
    p3 = e.board.create("P3", status="backlog", role="planner", priority=3)
    p1 = e.board.create("P1", status="backlog", role="planner", priority=1)
    planned = e.board.create("Planned", status="planned", role="programmer", priority=2)
    order = [t.id for t, _ in e.candidates()]
    # planned has no advantage over backlog: pure priority order (p1, planned p2, p3)
    assert order == [p1.id, planned.id, p3.id]


def test_candidates_do_not_crash_on_unknown_status(cfg):
    _parallel_cfg(cfg)
    e = make_engine(cfg, happy_agent, FixedBudget(4))
    e.board.create("Odd", status="needs_human", role="programmer", priority=1)
    plain = e.board.create("Plain", status="planned", role="programmer", priority=2)
    assert plain.id in [t.id for t, _ in e.candidates()]


def test_agent_workspace_carries_requester_trailer(cfg):
    cfg.git.co_author = None
    cfg.git.commit_identity = "koi-author"
    e = make_engine(cfg, happy_agent)
    t = e.board.create("credit", "", status="planned", requested_by="Ada <ada@example.com>")
    assert e._identity([t]) == (None, ["Co-authored-by: Ada <ada@example.com>"])
    cfg.git.co_author = "off"
    assert e._identity([t]) == (None, [])
    assert e._identity([e.board.create("none", "")]) == (None, [])


_FMT = "%an|%ae|%cn|%B"


@pytest.fixture
def real_ident(monkeypatch):
    """Drop the hermetic GIT_AUTHOR_*/GIT_COMMITTER_* overrides so the workspace's git config decides."""
    for who in ("AUTHOR", "COMMITTER"):
        for k in ("NAME", "EMAIL"):
            monkeypatch.delenv(f"GIT_{who}_{k}", raising=False)


def _log(repo, ref="main", n=1):
    return git("log", f"-{n}", f"--format={_FMT}", ref, cwd=repo)


def _identity_run(cfg, mode, requested_by="Ada <ada@example.com>"):
    cfg.git.co_author = None
    cfg.git.commit_identity = mode
    envs = []

    def agent(role, spec, verdicts=None):
        envs.append((role, spec.env))
        happy_agent(role, spec, verdicts)
    e = make_engine(cfg, agent)
    e.envs = envs
    t = e.board.create("Add feature", requested_by=requested_by) if requested_by else e.board.create("Add feature")
    run_until_quiet(e)
    t = e.board.get(t.id)
    assert t.status == "ready_to_merge"
    return e, t


def test_human_author_on_agent_commit_and_merge(cfg, real_ident):
    e, t = _identity_run(cfg, "human-author")
    first = _log(cfg.repo, t.meta["branch"])
    assert first.startswith("Ada|ada@example.com|koi|")
    assert "Co-authored-by: koi <koi@localhost>" in first
    assert e.runner.started and e.merge(e.board.get(t.id))
    merged = _log(cfg.repo)
    assert "(merged by koi)" in merged and merged.startswith("Ada|ada@example.com|koi|")
    assert "Co-authored-by: koi <koi@localhost>" in merged
    env = [x for r, x in e.envs if r == "programmer"][0]
    assert env["GIT_AUTHOR_NAME"] == "Ada" and env["GIT_AUTHOR_EMAIL"] == "ada@example.com"
    assert env["GIT_COMMITTER_NAME"] == "koi" and env["GIT_COMMITTER_EMAIL"] == "koi@localhost"


def test_ticket_without_requester_uses_repo_identity(cfg, real_ident):
    e, t = _identity_run(cfg, "human-author", requested_by=None)
    first = _log(cfg.repo, t.meta["branch"])
    assert first.startswith("t|t@t|koi|") and "Co-authored-by: koi <koi@localhost>" in first


def test_no_git_identity_keeps_koi_author(cfg, real_ident):
    git("config", "--unset", "user.name", cwd=cfg.repo)
    git("config", "--unset", "user.email", cwd=cfg.repo)
    e, t = _identity_run(cfg, "human-author", requested_by=None)
    first = _log(cfg.repo, t.meta["branch"])
    assert first.startswith("koi|koi@localhost|koi|") and "Co-authored-by" not in first


def test_koi_author_reproduces_old_output(cfg, real_ident):
    e, t = _identity_run(cfg, "koi-author")
    first = _log(cfg.repo, t.meta["branch"])
    assert first.startswith("koi|koi@localhost|koi|") and "Co-authored-by: Ada <ada@example.com>" in first
    assert "Co-authored-by: koi" not in first
    env = [x for r, x in e.envs if r == "programmer"][0]
    assert env["GIT_AUTHOR_NAME"] == "koi" and env["GIT_AUTHOR_EMAIL"] == "koi@localhost"


def test_identity_off_adds_nothing(cfg, real_ident):
    e, t = _identity_run(cfg, "off")
    first = _log(cfg.repo, t.meta["branch"])
    assert first.startswith("koi|koi@localhost|koi|") and "Co-authored-by" not in first


def _release_msg(cfg, no_human=False):
    def agent(role, spec, verdicts=None):
        if role == "programmer":
            (spec.workdir / "repo" / "CHANGELOG.md").write_text("# Changelog\n\n## Unreleased\n- feature\n")
            git("add", ".", cwd=spec.workdir / "repo")
            git("commit", "-q", "-m", f"{spec.ticket_id}: x", cwd=spec.workdir / "repo")
            write_result(spec, {"status": "success", "summary": "built"})
        else:
            happy_agent(role, spec, verdicts)
    cfg.git.co_author = None
    if no_human:
        git("config", "--unset", "user.name", cwd=cfg.repo)
        git("config", "--unset", "user.email", cwd=cfg.repo)
    cfg.git.commit_identity = "human-author"
    cfg.git.work_branch = "dev"
    e = make_engine(cfg, agent)
    t = e.board.create("Add feature", requested_by="Ada <ada@example.com>")
    run_until_quiet(e)
    assert e.merge(e.board.get(t.id))
    e.release()
    return _log(cfg.repo, "main")


def test_release_merge_author_is_project_human_with_requesters(cfg, real_ident):
    msg = _release_msg(cfg)
    assert msg.startswith("t|t@t|koi|Release v")
    assert "Co-authored-by: koi <koi@localhost>" in msg and "Co-authored-by: Ada <ada@example.com>" in msg
    assert msg.count("Co-authored-by: Ada") == 1


def test_release_without_project_human_stays_koi_authored(cfg, real_ident):
    msg = _release_msg(cfg, no_human=True)
    assert msg.startswith("koi|koi@localhost|koi|Release v")
    assert "Co-authored-by: Ada <ada@example.com>" in msg


class UnreadableBudget:
    """Subscription-like budget whose /usage reads fail `misses` times, then succeed."""

    def __init__(self):
        self.read_failures = 0
        self.readable = False

    def gate(self, fresh=False):
        if self.readable:
            return Gate(2, "usage 10% used")
        return Gate(1, "usage unknown: running 1 agent at a time to be safe")

    def ticket_over_budget(self, tid):
        return False

    def run_budget_usd(self, tid):
        return None


def test_usage_warning_only_after_three_failed_reads_then_resolved(cfg):
    sent = []
    budget = UnreadableBudget()
    e = Engine(cfg, runner=FakeRunner(lambda r, s: None), budget=budget,
               notifier=lambda msg, *a, **k: sent.append((msg, k.get("kind"))))

    def tick_with_failures(n):
        budget.read_failures += n
        e.note_gate(budget.gate())

    tick_with_failures(1)
    tick_with_failures(1)
    assert not [m for m, _ in sent if "Can't read" in m]  # 1-2 failures: no warning
    tick_with_failures(1)
    warnings = [m for m, _ in sent if "Can't read" in m]
    assert len(warnings) == 1  # 3: warning, once
    tick_with_failures(2)
    assert len([m for m, _ in sent if "Can't read" in m]) == 1  # still one warning, not repeated

    budget.readable, budget.read_failures = True, 0
    e.note_gate(budget.gate())
    assert any("readable again" in m for m, _ in sent)
    assert sum("readable again" in m for m, _ in sent) == 1
    assert sum("Can't read" in m for m, _ in sent) == 1


def test_two_failures_then_success_never_warns(cfg):
    sent = []
    budget = UnreadableBudget()
    e = Engine(cfg, runner=FakeRunner(lambda r, s: None), budget=budget,
               notifier=lambda msg, *a, **k: sent.append((msg, k.get("kind"))))
    budget.read_failures = 2
    e.note_gate(budget.gate())
    budget.readable, budget.read_failures = True, 0
    e.note_gate(budget.gate())
    assert not [m for m, _ in sent if "Can't read" in m or "readable again" in m]


# ---- fallback tool while the usage gate is closed (T-177) ----
def _fallback_engine(cfg, fake_tool, **meta):
    cfg.fallback_tool, cfg.fallback_stages = "fake", ["planned"]
    e = make_engine(cfg, lambda role, spec: None, FixedBudget(0))
    t = e.board.create("Small", status="planned", role="programmer")
    e.board.update(t.id, **{"complexity": "small", **meta})
    return e, t


def test_fallback_runs_eligible_stage_while_gate_closed(cfg, fake_tool):
    e, t = _fallback_engine(cfg, fake_tool)
    e.tick()
    run = e.store.runs(t.id)[0]
    assert run["tool"] == "fake" and run["fallback"] == 1
    assert e.paused_until() is not None  # still paused for everything else
    assert any("fallback: Claude paused" in ev["message"] for ev in e.store.events(50))


def test_fallback_skips_sensitive_ticket(cfg, fake_tool):
    e, t = _fallback_engine(cfg, fake_tool, risk="sensitive")
    e.tick()
    assert not e.runner.started and e.paused_until() is not None


def test_fallback_off_by_default(cfg, fake_tool):
    e = make_engine(cfg, lambda role, spec: None, FixedBudget(0))
    e.board.create("Small", status="planned", role="programmer")
    e.tick()
    assert not e.runner.started and e.paused_until() is not None


def test_fallback_runs_are_excluded_from_model_learning(cfg, fake_tool):
    from koi import modelstats
    e, t = _fallback_engine(cfg, fake_tool)
    e.tick()
    run = e.store.runs(limit=5)[0]
    e.store.db.execute("UPDATE runs SET quality = 1 WHERE id = ?", (run["id"],))
    assert modelstats.scores(e.store) == {}


def test_old_database_migrates(tmp_path):
    import sqlite3
    db = tmp_path / "old.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE runs (id INTEGER PRIMARY KEY AUTOINCREMENT, ticket_id TEXT, role TEXT, model TEXT,"
              " started_at TEXT, status TEXT DEFAULT 'running')")
    c.commit(); c.close()
    s = Store(db)
    assert {r[1] for r in s.db.execute("PRAGMA table_info(runs)")} >= {"tool", "fallback"}


# ---- T-186: a base that keeps moving is a race, not a failure
def _review_ticket_with_conflict_setup(cfg):
    e = make_engine(cfg, happy_agent)
    ok = e.board.create("Ok")
    run_until_quiet(e)
    cfg.git.auto_merge = False
    branch = e.board.get(ok.id).meta["branch"]
    if gitops.merges_cleanly(cfg.repo, branch, "refs/heads/main") is None:
        pytest.skip("git merge-tree --write-tree needs git >= 2.38")
    return e, ok.id


def _move_base(cfg, n):
    (cfg.repo / "feature.py").write_text(f"print('other {n}')\n")
    git("add", ".", cwd=cfg.repo)
    git("commit", "-q", "-m", f"main change {n}", cwd=cfg.repo)


def test_base_moving_twice_in_review_is_not_counted(cfg):
    e, tid = _review_ticket_with_conflict_setup(cfg)
    for n in range(1, 5):
        e.board.update(tid, status="review")
        _move_base(cfg, n)
        e.sync_remote(force=True)
        t = e.board.get(tid)
        assert t.status == "in_progress"
        assert int(t.meta.get("conflicts") or 0) == (1 if n else 0)  # only the first one counts


def test_conflict_on_unchanged_base_is_counted_until_the_limit(cfg):
    e, tid = _review_ticket_with_conflict_setup(cfg)
    _move_base(cfg, 1)
    for n in range(1, cfg.limits.max_conflict_retries):
        e.board.update(tid, status="review")
        e.sync_remote(force=True)
        assert e.board.get(tid).status == "in_progress"
        assert int(e.board.get(tid).meta["conflicts"]) == n
    e.board.update(tid, status="review")
    e.sync_remote(force=True)
    assert e.board.get(tid).status == "needs_human"


def test_uncounted_races_have_a_hard_cap(cfg):
    e, tid = _review_ticket_with_conflict_setup(cfg)
    cap = 3 * cfg.limits.max_conflict_retries
    for n in range(1, cap + 2):
        e.board.update(tid, status="review")
        _move_base(cfg, n)
        e.sync_remote(force=True)
        if e.board.get(tid).status == "needs_human":
            break
    assert e.board.get(tid).status == "needs_human"
    assert n == cap + 1  # first conflict counted, then `cap` races


def test_resolver_on_leaves_review_conflicts_to_merge(cfg):
    e, tid = _review_ticket_with_conflict_setup(cfg)
    cfg.git.auto_merge = True
    cfg.limits.conflict_resolver = True
    e.board.update(tid, status="review")
    _move_base(cfg, 1)
    e.sync_remote(force=True)
    assert e.board.get(tid).status == "review"


def test_unknown_reset_warns_once_until_known_again(cfg):
    from koi import usage as usage_mod
    from koi.budget import SubscriptionBudget
    from koi.store import Store
    u = usage_mod.Usage(session=usage_mod.Window(20, None), subscription=True)
    cfg.billing.pace = "even"
    store = Store(cfg.db_path)
    budget = SubscriptionBudget(cfg, store, fetch=lambda: u, max_age_s=0)
    e = Engine(cfg, runner=FakeRunner(lambda r, s: None), budget=budget)

    def timing_events():
        return [ev for ev in e.store.events(limit=100) if ev["kind"] == "usage_timing"]

    for _ in range(3):
        e.note_gate(budget.gate())
    assert len(timing_events()) == 1
    u.session.resets = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=2)
    e.note_gate(budget.gate())
    u.session.resets = None
    e.note_gate(budget.gate())
    assert len(timing_events()) == 2


def _finish_first_setup(cfg):
    cfg.git.auto_merge = True
    cfg.limits.conflict_resolver = True
    cfg.billing.max_parallel = 1
    e = make_engine(cfg, happy_agent, FixedBudget(1))
    m = e.board.create("Merging one", status="ready_to_merge", role="programmer", branch="koi/m")
    new = e.board.create("New build", status="planned", role="programmer", priority=1)
    e._parked_merge[m.id] = {"why": "no free slot"}
    return e, m, new


def test_finish_first_resolver_starts_before_higher_priority_build(cfg):
    e, m, new = _finish_first_setup(cfg)
    merged = []
    e.merge = lambda t: (merged.append(t.id), e._unpark_merge(t.id))
    e.schedule()
    assert merged == [m.id]


def test_finish_first_reserves_slot_while_resolver_waits(cfg):
    e, m, new = _finish_first_setup(cfg)
    e._resolver_blocker = lambda active=None: "no free resolver slot"
    e.merge = lambda t: None
    tried = []
    e.try_start = lambda t, role: tried.append(t.id) or True
    e.schedule()
    assert tried == [] and e.store.get("resolver_reserved") == m.id
    cfg.billing.max_parallel = 2  # a second slot is free for others
    e.budget.allowed = 2
    e.schedule()
    assert tried == [new.id]


def test_max_merging_blocks_new_builds_but_not_planning(cfg):
    cfg.billing.max_parallel = 3
    cfg.limits.max_merging = 1
    cfg.limits.plan_ahead = 10
    e = make_engine(cfg, happy_agent, FixedBudget(3))
    for n in range(2):
        e.board.create(f"M{n}", status="ready_to_merge", role="programmer", branch=f"koi/m{n}")
    build = e.board.create("Build", status="planned", role="programmer")
    idea = e.board.create("Idea", status="backlog", role="planner")
    ids = [t.id for t, _ in e.candidates()]
    assert build.id not in ids and idea.id in ids
    cfg.limits.max_merging = 2
    assert build.id in [t.id for t, _ in e.candidates()]


def test_paused_gate_starts_nothing_then_resolver_first(cfg):
    e, m, new = _finish_first_setup(cfg)
    merged = []
    e.merge = lambda t: (merged.append(t.id), e._unpark_merge(t.id))
    e.store.set("paused", "1")
    e.schedule()
    assert merged == []
    e.store.set("paused", None)
    e.schedule()
    assert merged == [m.id]
def _cap_engine(cfg, seen):
    def script(role, spec):
        seen.append(spec.max_turns)
        happy_agent(role, spec)
    return make_engine(cfg, script)


def _started_event(e):
    return " | ".join(" ".join(str(x) for x in tuple(ev)) for ev in e.store.events() if "turns" in " ".join(str(x) for x in tuple(ev)))


def test_start_run_turn_cap_learned_stage_and_fixed(cfg):
    import dataclasses

    # no history: floor x complexity factor, shown in the run_started event
    seen = []
    e = _cap_engine(cfg, seen)
    base = cfg.roles["programmer"].max_turns
    _planned(e)
    e.tick()
    assert seen[-1] >= base and seen[-1] <= 3 * base
    assert f"{seen[-1]} turns" in str(_started_event(e))

    # an explicit stage max_turns wins verbatim
    seen = []
    e = _cap_engine(cfg, seen)
    orig = e._stage
    e._stage = lambda t, role=None: dataclasses.replace(orig(t, role), max_turns=7)
    _planned(e)
    e.tick()
    assert seen[-1] == 7 and "stage max_turns" in str(_started_event(e))


def test_start_run_learn_turns_false_uses_role_cap(cfg):
    seen = []
    cfg.limits.learn_turns = False
    e = _cap_engine(cfg, seen)
    _planned(e)
    e.tick()
    assert seen == [cfg.roles["programmer"].max_turns]
    assert "fixed role cap" in str(_started_event(e))
