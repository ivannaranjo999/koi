"""Closing or pausing a ticket stops its running work; koi's own status changes stop nothing (T-469)."""

import json
import threading
import time

import pytest

from koi import ops, person_stop
from koi import workflow as w
from koi.background import BackgroundPool
from koi.board import HUMAN_STATUS, Ticket
from koi.cli import main
from koi.runners import RunState
from koi.telegram import TelegramBot

from conftest import git, settle
from engine_helpers import FixedBudget, _planned, happy_agent, make_engine, run_until_quiet
from workflows import old_roles

CLOSED = "stopped: the ticket was closed"


def working(role, spec):
    """An agent in the middle of its work: a file, no result yet."""
    (spec.workdir / "repo" / f"wip{spec.run_id}.py").write_text("x = 1\n")


def engine(cfg, script=working, budget=None):
    """An engine whose agents run until they are stopped (or put in `ended`)."""
    e = make_engine(cfg, script, budget)
    e.runner.stopped, e.runner.ended = [], set()

    def stop(handle):
        e.runner.stopped.append(handle)
        e.runner.ended.add(handle)

    e.runner.stop = stop
    e.runner.poll = lambda h, wd: RunState(h not in e.runner.ended, None if h not in e.runner.ended else 0)
    return e


def notices(e):
    return [ev["message"] for ev in e.store.events(200) if ev["kind"] == "notice"]


def close(e, tid):
    return ops.mark_done(e.cfg, e.store, e.board, tid, "marked done")


def test_close_stops_only_this_tickets_run(cfg):
    e = engine(cfg)
    a, b = _planned(e), _planned(e)
    e.tick()
    runs = {r["ticket_id"]: r for r in e.store.active_runs()}
    assert set(runs) == {a.id, b.id}
    close(e, a.id)
    e.tick(); e.tick()
    assert e.runner.stopped == [runs[a.id]["handle"]]
    assert [r["ticket_id"] for r in e.store.active_runs()] == [b.id]
    t, run = e.board.get(a.id), e.store.run(runs[a.id]["id"])
    assert (t.status, t.meta["attempts"]) == ("done", 0)
    assert (run["status"], run["outcome"]) == ("interrupted", CLOSED)
    assert f"wip{run['id']}.py" in git("ls-tree", "--name-only", t.meta["branch"], cwd=cfg.repo)
    assert len(e.runner.started) == 2
    said = [n for n in notices(e) if a.id in n]
    assert any(CLOSED in n for n in said) and not any("restart" in n for n in said)
    assert CLOSED in ops.show_text(cfg, e.board, e.store, a.id) and CLOSED in t.body


def test_pause_then_resume_goes_on_from_the_saved_branch(cfg):
    seen = []

    def script(role, spec):
        seen.append(sorted(p.name for p in (spec.workdir / "repo").glob("wip*.py")))
        working(role, spec)

    e = engine(cfg, script)
    t = _planned(e)
    e.tick()
    ops.pause(e.store, e.board, t.id)
    e.tick(); e.tick()
    run = e.store.runs(t.id)[0]
    assert run["outcome"] == "stopped: the ticket was paused" and len(e.runner.started) == 1
    ops.resume(e.store, e.board, t.id)
    e.tick(); e.tick()
    assert seen == [[], [f"wip{run['id']}.py"]] and len(e.runner.stopped) == 1
    assert HUMAN_STATUS not in e.board.get(t.id).meta


def test_run_that_ends_in_the_same_tick_keeps_its_result(cfg):
    def script(role, spec):
        happy_agent(role, spec)
        p = spec.workdir / "out" / "result.json"
        p.write_text(json.dumps({**json.loads(p.read_text()), "human_actions": [{"what": "set a key"}]}))

    e = make_engine(cfg, script)
    e.runner.stop = lambda h: pytest.fail("it ended by itself")
    t = _planned(e)
    e.tick()
    close(e, t.id)
    e.tick(); e.tick()
    run, t = e.store.runs(t.id)[0], e.board.get(t.id)
    assert (run["status"], run["outcome"], t.status) == ("finished", "success", "done")
    assert len(e.runner.started) == 1 and e.board.handoffs(t.id)
    assert [a["what"] for a in t.human_actions] == ["set a key"]
    assert "feature.py" in git("ls-tree", "--name-only", t.meta["branch"], cwd=cfg.repo)


@pytest.mark.parametrize("fails", [False, True])
def test_close_while_the_run_is_processed(cfg, monkeypatch, fails):
    e = make_engine(cfg, happy_agent)
    t = _planned(e)
    e.tick()

    def late(*a, **k):
        close(e, t.id)
        if fails:
            raise RuntimeError("boom")

    monkeypatch.setattr(e, "stage_brain", late)  # after the last look at the ticket
    e.tick(); e.tick()
    assert e.board.get(t.id).status == "done" and len(e.runner.started) == 1


def test_close_while_a_run_starts(cfg):
    e = engine(cfg, lambda role, spec: close(e, spec.ticket_id))
    t = _planned(e)
    e.tick()
    assert e.board.get(t.id).status == "done"
    e.tick()
    assert e.store.active_runs() == [] and e.store.runs(t.id)[0]["outcome"] == CLOSED


def test_lost_container_of_a_closed_ticket_does_not_restart(cfg):
    e = engine(cfg)
    t = _planned(e)
    e.tick()
    close(e, t.id)
    e.runner.ended.add(e.store.active_runs()[0]["handle"])  # `docker stop` by hand
    e.tick()
    assert e.store.runs(t.id)[0]["outcome"] == CLOSED and not any("restart" in n for n in notices(e))


@pytest.mark.parametrize("status", ["done", "needs_human", "paused", "review"])
def test_koi_own_changes_stop_nothing(cfg, status):
    e = engine(cfg)
    t = _planned(e)
    e.tick()
    e.board.update(t.id, status=status)
    e.tick()
    assert e.runner.stopped == [] and len(e.store.active_runs()) == 1


def test_a_whole_run_of_the_pipeline_stops_nothing(cfg):
    e = make_engine(cfg, happy_agent)
    e.runner.stop = lambda h: pytest.fail("stopped")
    t = e.board.create("Add feature")
    ops.set_status(e.board, t.id, "backlog", "moved to backlog")
    run_until_quiet(e)
    assert e.board.get(t.id).status in ("ready_to_merge", "done")


def test_reason_covers_every_way_out():
    def why(status, human=None):
        return person_stop.reason(Ticket(None, {"id": "T-001", "status": status, HUMAN_STATUS: human or status}, ""),
                                  old_roles())

    assert why("done") == "the ticket was closed" and why("dropped") == "the ticket was dropped"
    assert why("needs_human") == "the ticket was moved to needs_human"
    assert [why(s) for s in ("backlog", "planned", "in_progress", "review", "testing", "ready_to_merge")] == [None] * 6
    assert why("done", human="paused") is None  # edited by hand since


def test_command_stage_is_stopped(cfg):
    cfg.workflow = w.Workflow([
        w.Stage("smoke", tool="command", command="sleep 99", on_pass="done", on_fail="needs_human"),
        w.Stage("done", kind="automatic")])
    e = engine(cfg, lambda role, spec: None)
    t = e.board.create("Job")
    e.board.update(t.id, status="smoke")
    e.tick()
    assert [r["tool"] for r in e.store.active_runs()] == ["command"]
    close(e, t.id)
    assert "running command" in person_stop.notice(cfg, e.store, e.board, t.id, True)
    e.tick()
    assert len(e.runner.stopped) == 1 and e.store.runs(t.id)[0]["outcome"] == CLOSED


def busy(cfg, auto_merge, key):
    """A ticket whose full check or merge tests run now."""
    cfg.git.verify_command, cfg.git.auto_merge = "make test", auto_merge
    cfg.git.check_command = "make check"
    e = make_engine(cfg, happy_agent)
    e.runner.verify_result = lambda cmd: (0, "ok") if cmd == "make check" and key == "merge" else (1, "FAILED x")
    t = e.board.create("Add feature")
    for _ in range(12):
        if key == "merge" and e.board.get(t.id).status == "ready_to_merge":
            break
        if key == "check" and e.board.get(t.id).status == "testing":
            e.runner.command_gate = threading.Event()
        e.tick()
        if e.background.is_running(f"{key}:{t.id}"):
            return e, t.id
        settle(e)
    # the full check passed: make the merge test again, on a moved base
    e.runner.command_gate = threading.Event()
    (cfg.repo / "feature_base.py").write_text("y = 2\n")
    git("add", ".", cwd=cfg.repo); git("commit", "-q", "-m", "base moved", cwd=cfg.repo)
    e._reusable_check = lambda *a: False
    e.merge(e.board.get(t.id))
    assert e.background.is_running(f"{key}:{t.id}")
    return e, t.id


@pytest.mark.parametrize("key", ["check", "merge"])
@pytest.mark.parametrize("quick", [False, True])  # quick: resumed before the stopped command returned
def test_background_work_is_stopped(cfg, key, quick):
    if key == "check":  # the check after the tester
        cfg.workflow = old_roles()
    e, tid = busy(cfg, False, key)
    status, starts = e.board.get(tid).status, len(e.runner.started)
    e._shows_queue = True
    e.show_running()
    ops.pause(e.store, e.board, tid)
    said = person_stop.notice(cfg, e.store, e.board, tid, True)
    assert ("full check" if key == "check" else "merge tests") in said
    e.stop_by_person()
    assert f"{key}-{tid}" in e.runner.stopped_commands
    if quick:
        ops.resume(e.store, e.board, tid)
    settle(e)
    t = e.board.get(tid)
    assert t.status == (status if quick else "paused") and (t.meta["attempts"], t.meta["bounces"]) == (0, 0)
    assert any("stopped: the ticket was paused" in n for n in notices(e))
    assert not e._merges and not e._checks and not e._stopped_jobs and len(e.runner.started) == starts


def test_queued_job_is_dropped():
    pool, gate = BackgroundPool(1), threading.Event()
    pool.submit("check:T-001", lambda: gate.wait(5), ticket_id="T-001")
    pool.submit("check:T-002", lambda: pytest.fail("ran"), ticket_id="T-002")
    assert not pool.drop_queued("check:T-001") and pool.drop_queued("check:T-002")
    fin, = pool.poll()
    assert fin.key == "check:T-002" and fin.error
    gate.set()
    while pool.running():
        time.sleep(0.005)


def test_answers_say_that_the_agent_is_stopped(cfg, capsys, monkeypatch):
    from koi import cli
    e = engine(cfg)
    a, b = _planned(e), _planned(e)
    e.tick()
    monkeypatch.setattr(cli, "_cfg", lambda args: cfg)
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    main(["-p", cfg.name, "pause", a.id])
    assert capsys.readouterr().out == f"{a.id} moved to paused\n"  # koi is not running
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: 1)
    main(["-p", cfg.name, "done", a.id])
    assert "koi will stop its running agent" in capsys.readouterr().out
    main(["-p", cfg.name, "pause"])
    assert "running ones finish" in capsys.readouterr().out
    bot = TelegramBot(e, [1], None)
    assert "koi will stop its running agent" in bot.handle(f"/pause {b.id}")


def test_project_pause_lets_agents_finish(cfg):
    e = engine(cfg, budget=FixedBudget())
    _planned(e)
    e.tick()
    ops.pause(e.store, e.board)
    e.tick()
    assert e.runner.stopped == [] and len(e.store.active_runs()) == 1


def test_dashboard_says_that_the_agent_is_stopped(cfg, monkeypatch):
    from koi.web import api_actions, common
    e = engine(cfg)
    t = _planned(e)
    e.tick()
    monkeypatch.setattr(common, "load_project", lambda name: cfg)
    monkeypatch.setattr(common, "read_state", lambda: {"supervisor": {"running": True}})
    for action in ("pause", "done"):
        r = api_actions.post_action(f"/api/projects/test/tickets/{t.id}/{action}", {})
        assert "koi will stop its running agent" in r["message"]
    e.tick()
    assert e.store.runs(t.id)[0]["outcome"] == CLOSED


def test_resolver_run_of_a_closed_ticket_is_stopped(cfg, tmp_path):
    e = engine(cfg)
    t = e.board.create("Job")
    e.board.update(t.id, status="ready_to_merge")
    wd = tmp_path / "run"
    (wd / "out").mkdir(parents=True)
    rid = e.store.add_run(t.id, "resolver", "sonnet")
    e.store.update_run(rid, handle="h", workdir=str(wd))
    e.stop_by_person()
    assert e.runner.stopped == []
    close(e, t.id)
    e.stop_by_person()
    assert e.runner.stopped == ["h"] and e.store.run(rid)["outcome"] == CLOSED
    assert e.board.get(t.id).status == "done"


def test_merge_stops_when_a_partner_is_closed(cfg):
    e, tid = busy(cfg, False, "merge")
    other = e.board.create("Partner", status="ready_to_merge")
    e._merges[tid]["members"].append(other.id)
    close(e, other.id)
    e.stop_by_person()
    settle(e)
    assert e.board.get(tid).status == "ready_to_merge"
    assert f"merge stopped: the ticket was closed ({other.id})" in e.board.get(tid).body
