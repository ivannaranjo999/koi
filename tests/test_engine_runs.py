"""Run lifecycle: lost runs, max-turns continuation, broken tickets."""

import json

from koi.engine_parts.outcomes import OutcomesMixin
from koi import fixed_values
from koi.engine import Engine
from koi.store import Store

from conftest import FakeRunner, git, write_result
from engine_helpers import FixedBudget, _planned, happy_agent, make_engine


# ---- T-009: runs lost to a reboot are interrupted, not failed
def _lost_engine(cfg, write_exit=None, write_res=False):
    def agent(role, spec):
        if role == "builder":
            (spec.workdir / "repo" / "wip.py").write_text("x = 1\n")
        if write_res:
            write_result(spec, {"status": "success", "summary": "ok"})
        if write_exit is not None:
            (spec.workdir / "out" / "exit_code").write_text(str(write_exit))

    e = make_engine(cfg, agent)
    return e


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


def test_broken_ticket_is_skipped_and_notified_once(cfg):
    notes = []
    store = Store(cfg.db_path)
    e = Engine(cfg, runner=FakeRunner(happy_agent), budget=FixedBudget(),
               notifier=lambda *a, **k: notes.append((a[0], k.get("kind"))), store=store)
    e.board.ensure()
    bad = e.board.root / "T-61-bad.md"
    bad.write_text("---\nid: T-61\ntitle: [a\n---\n\n## Goal\nx\n")
    for _ in range(3):
        e.tick()
    assert e.runner.started == []
    assert [n for n in notes if n[1] == "broken"] == [(notes[0][0], "broken")] and "T-61-bad.md" in notes[0][0]
    t = e.board.create("Real work")
    assert t.id == "T-62"
    bad.write_text("---\nid: T-61\ntitle: [c\n---\n")  # changed, still broken
    e.tick()
    assert len([n for n in notes if n[1] == "broken"]) == 2
    bad.write_text("---\nid: T-61\ntitle: 'ok'\nstatus: done\n---\n")
    e.tick()
    assert e.store.get("broken_notified") == "[]"


def test_broken_done_ticket_does_not_break_tick_or_release_list(cfg):
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Shipped")
    e.board.update(t.id, status="done")
    e.store.set("unreleased_tickets", '["%s"]' % t.id)
    t.path.write_text(f"---\nid: {t.id}\ntitle: [a\nstatus: done\n---\n")
    e.tick()
    assert e.unreleased_tickets() == []


def test_ticket_broken_while_agent_runs_fails_the_run(cfg):
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Fragile")
    e.tick()  # builder starts
    assert e.store.active_runs()
    t.path.write_text(f"---\nid: {t.id}\ntitle: [a\n---\n")  # hand-broken while the agent runs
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


def test_max_turns_without_any_progress_fails_after_two_runs(cfg, monkeypatch):
    monkeypatch.setattr(OutcomesMixin, "_stall_escalation", lambda *a: None)  # a stall would otherwise move the next run a tier up (T-358)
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


def test_max_turns_no_progress_on_branch_with_earlier_commits(cfg, monkeypatch):
    """The branch already has commits from an earlier stage; a run that adds none and writes no handoff is
    no progress, even on its first continuation."""
    stall = _max_turns_script(commit=False, handoff=False)

    def script(role, spec):
        return happy_agent(role, spec) if role == "builder" else stall(role, spec)

    monkeypatch.setattr(OutcomesMixin, "_stall_escalation", lambda *a: None)  # a stall would otherwise move the next run a tier up (T-358)
    e = make_engine(cfg, script)
    t = _planned(e)
    e.board.update(t.id, then_roles=["uiux"])
    e.tick()
    e.tick()  # the builder passes with a commit, uiux starts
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


def test_progress_resets_the_stalled_counter(cfg, monkeypatch):
    monkeypatch.setattr(OutcomesMixin, "_stall_escalation", lambda *a: None)  # a stall would otherwise move the next run a tier up (T-358)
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


def test_failure_escalation_reason_and_retry_decision(cfg, cost_bias, monkeypatch):
    def script(role, spec):
        if role == "builder":
            write_result(spec, {"status": "failed", "summary": "boom"})
        else:
            happy_agent(role, spec)
    monkeypatch.setattr(fixed_values, "ESCALATE_AFTER", 1)
    e = make_engine(cfg, script)
    t = _planned(e)
    e.board.update(t.id, complexity="small")
    e.tick(); e.tick()
    t = e.board.get(t.id)
    assert int(t.meta.get("attempts") or 0) == 1
    assert e.choose_model(t, "builder")[1].startswith("escalated: sonnet → opus after 1 failed attempt (")
    assert any("-> escalated to" in (d.get("reason") or d.get("why") or str(dict(d)))
               for d in e.store.decisions(t.id) if d["kind"] == "retry")


def test_old_database_migrates(tmp_path):
    import sqlite3
    db = tmp_path / "old.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE runs (id INTEGER PRIMARY KEY AUTOINCREMENT, ticket_id TEXT, role TEXT, model TEXT,"
              " started_at TEXT, status TEXT DEFAULT 'running')")
    c.commit(); c.close()
    s = Store(db)
    assert {r[1] for r in s.db.execute("PRAGMA table_info(runs)")} >= {"tool", "fallback"}
