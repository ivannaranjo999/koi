"""koi is killed at the write that moves the ticket on, when all other steps of finishing the run are done (T-517).
After the restart everything must look as if koi had never been killed: nothing twice, nothing lost, no second run.

A new step of finishing a run that is not guarded by `Engine._once` fails here: add a case when you add an outcome."""

import re
from collections import Counter

import pytest

from conftest import settle, write_result
from engine_helpers import _planned, happy_agent, make_engine
from koi import ops, run_recovery
from koi.board import Board
from koi.engine import Engine
from koi.store import Store
from test_conflicts import LINES, _replace, _scenario, resolving_agent
from test_outage import _down
from test_run_recovery import EXTRAS, Killed

FLOOR = {"complexity": "small", "min_tiers": {"programmer": "large", "reviewer": "large", "builder": "large"}}
STARTED = {"status": "in_progress", "started_from": "backlog", "priority": 3}
LOOP = {"loops": {"review": 1}}
PARTS = {f"0{n}-part.md": f"---\ntitle: Part {n}\nrole: programmer\npriority: {n}\npriority_reason: because\n---\nbody\n"
         for n in (1, 5)}


def _agent(tickets=None, investigation="", **result):
    def play(role, spec):
        if role in ("programmer", "builder"):
            happy_agent("programmer", spec)
        out = spec.workdir / "out"
        for name, text in (tickets or {}).items():
            (out / "tickets" / name).write_text(text)
        if investigation:
            (out / "investigation.md").write_text(investigation)
        write_result(spec, {"status": "success", "summary": "ok", **EXTRAS, **result}, f"# {role}\nwhat I did\n")
    return play


# name: role, agent, the ticket's fields before the run
CASES = {
    "coding": ("programmer", _agent(), FLOOR),
    "coding, next coding role": ("programmer", _agent(), {**FLOOR, "then_roles": ["uiux"]}),
    "coding, solo lane": ("programmer", _agent(), {"complexity": "small"}),
    "failed": ("programmer", _agent(status="failed"), {}),
    "failed, attempts used up": ("programmer", _agent(status="failed"), {"attempts": 9}),
    "asks a person": ("programmer", _agent(status="needs_human", human_only=True, questions=["Pay?"]), {}),
    "plan": ("planner", _agent(investigation="found it"), {"status": "backlog"}),
    "plan with a question": ("planner", _agent(status="needs_human", questions=["Which one?"]), {"status": "backlog"}),
    "split": ("planner", _agent(PARTS), {"status": "backlog", "priority": 3}),
    "build": ("builder", _agent(PARTS), {**FLOOR, "status": "in_progress"}),
    "build that splits": ("builder", _agent(PARTS, "found it"), STARTED),
    "architecture review": ("architect", _agent(PARTS), {"status": "backlog", "review": "architecture"}),
    "approved": ("reviewer", _agent(verdict="approve"), FLOOR),
    "rejected, bounces used up": ("reviewer", _agent(verdict="changes_requested"), {"bounces": 9}),
    "rejected, loops used up": ("reviewer", _agent(verdict="changes_requested"), LOOP),
    "tested, full check": ("tester", _agent(verdict="pass"), {"status": "testing"}),
    "closed by a person": ("programmer", _agent(), {}),
    "AI service outage": ("programmer", _down, {}),
}
RESOLVERS = {
    "resolved": resolving_agent(extra=EXTRAS),
    "resolved with more changes": resolving_agent(
        "line 1\nbase and feature\n" + "".join(LINES[2:-1]) + "sneaky\n", extra=EXTRAS),
    "resolver failed": _agent(status="failed"),
    "resolver hit by an outage": _down,
}


def _state(e):
    """All that a person or the next stage can see, without times and commit ids."""
    def plain(text):
        return re.sub(r"\b[0-9a-f]{12,40}\b", "SHA", re.sub(r"\d{4}-\d\d-\d\d[ T]\d\d:\d\d", "TIME", str(text)))
    seen = Counter()
    for t in e.board.tickets():
        seen.update(f"{t.id} {k}: {plain(v)}" for k, v in t.meta.items() if k not in ("updated", "created"))
        seen.update(f"{t.id} body: {plain(line)}" for line in t.body.splitlines())
        seen.update(f"{t.id} handoff {h.name}" for h in e.board.handoffs(t.id))
    seen.update(f"event {ev['kind']}: {plain(ev['message'])}" for ev in e.store.events(limit=500)
                if ev["kind"] not in ("run_recovered", "run_copies_removed"))  # said about the restart itself
    seen.update(f"decision {d['kind']} {d['choice']} {d['ticket_id']}" for d in e.store.decisions(limit=500))
    seen.update(f"run {r['id']} {r['role']} {r['status']} {r['outcome']} {r['cost_usd']}" for r in e.store.runs())
    seen.update(f"{k}: {v}" for k, v in e.store.state_prefix("resolver").items())
    return seen


def _killed_when_it_moves(monkeypatch, call):
    """Run `call`; koi dies before it writes a new status or role, ends the resolver's state, marks the run as
    interrupted, or forgets the note."""
    write, put, update = Board._write, Store.set, Store.update_run
    before = {}

    def moving(t):
        now = (t.status, t.role)
        if t.path.exists() and before.setdefault(t.id, now) != now:
            raise Killed
        write(t)

    def setting(self, key, value):
        if key.startswith("resolver:"):
            raise Killed
        put(self, key, value)

    def ending(self, run_id, **fields):
        if fields.get("status") == "interrupted":
            raise Killed
        update(self, run_id, **fields)

    def forgetting(store, run_id):
        raise Killed
    with monkeypatch.context() as m:
        m.setattr(Board, "_write", staticmethod(moving))
        m.setattr(Store, "set", setting)
        m.setattr(Store, "update_run", ending)
        m.setattr(run_recovery, "forget", forgetting)
        with pytest.raises(Killed):
            call(before)


def _finish(e, monkeypatch, kill, agent):
    """Process the ended run, with or without a kill; the engine to look at afterwards."""
    if not kill:
        e.check_runs()
        return e

    def call(before):
        before.update({t.id: (t.status, t.role) for t in e.board.tickets()})
        e.check_runs()
    _killed_when_it_moves(monkeypatch, call)
    e = make_engine(e.cfg, agent)
    e.sweep_run_copies()
    e.check_runs()
    assert e.store.state_prefix(run_recovery.KEY) == {}
    return e


def _both(tmp_path, one):
    """The state after the same run without and with a kill, each in its own project."""
    states = []
    for kill in (False, True):
        folder = tmp_path / ("killed" if kill else "whole")
        folder.mkdir()
        states.append(_state(one(folder, kill)))
    whole, killed = states
    assert (killed - whole, whole - killed) == (Counter(), Counter())  # (twice, lost)


@pytest.mark.parametrize("name", CASES)
def test_nothing_twice_and_nothing_lost(project, tmp_path, monkeypatch, name):
    role, agent, fields = CASES[name]
    monkeypatch.setattr(Engine, "resume_checks", lambda self: None)  # the check itself runs on a thread

    def one(folder, kill):
        cfg = project(folder)
        if name == "coding, solo lane":
            cfg.lane.solo, cfg.lane.solo_review = True, "never"
        if name == "tested, full check":
            cfg.git.check_command = "true"
        if fields is LOOP:
            stage = cfg.workflow.get("review")
            stage.on_fail, stage.max_loops = "backlog", 1
        e = make_engine(cfg, happy_agent)
        t = _planned(e)
        if role in ("reviewer", "tester"):  # they look at a branch
            e.start_run(t, "programmer")
            e.check_runs()
        e.board.update(t.id, **fields)
        e.runner.script = agent
        e.start_run(e.board.get(t.id), role)
        if name == "closed by a person":
            ops.mark_done(e.cfg, e.store, e.board, t.id, "marked done")
        return _finish(e, monkeypatch, kill, agent)
    _both(tmp_path, one)


@pytest.mark.parametrize("name", RESOLVERS)
def test_nothing_twice_after_a_conflict_resolver(project, tmp_path, monkeypatch, name):
    def one(folder, kill):
        e, t, _ = _scenario(project(folder), folder, RESOLVERS[name], {"app.py": _replace(1, "base\n")},
                            {"app.py": _replace(1, "feature\n")})
        e.merge(t)
        settle(e)  # the resolver starts
        with monkeypatch.context() as m:
            m.setattr(Engine, "merge", lambda self, t: False)
            return _finish(e, monkeypatch, kill, RESOLVERS[name])
    _both(tmp_path, one)


def test_a_person_who_took_the_ticket_at_the_limit_keeps_it(cfg, monkeypatch):
    role, agent, fields = CASES["failed, attempts used up"]
    e = make_engine(cfg, agent)
    t = e.board.update(_planned(e).id, **fields)
    e.start_run(t, role)

    def paused_then_killed(*a, **k):
        ops.set_status(e.board, t.id, "paused", "by hand")
        raise Killed
    with monkeypatch.context() as m:
        m.setattr(e, "_replan", paused_then_killed)
        with pytest.raises(Killed):
            e.check_runs()
    e = make_engine(cfg, agent)
    e.sweep_run_copies()
    assert e.board.get(t.id).status == "paused" and e.store.state_prefix(run_recovery.KEY) == {}


def test_a_waiting_question_still_reaches_the_phone(cfg, monkeypatch):
    role, agent, fields = CASES["plan with a question"]
    e = make_engine(cfg, agent)
    t = e.board.update(_planned(e).id, **fields)
    e.start_run(t, role)
    pushed, real = [], Engine._needs_human

    def hold(self, *a, push=True, **k):
        pushed.append(push)
        real(self, *a, push=push, **k)
    monkeypatch.setattr(Engine, "_needs_human", hold)
    _finish(e, monkeypatch, True, agent)
    assert pushed == [True, True]  # the killed try and the one that got through


def test_a_resolution_saved_just_before_the_kill_is_not_called_lost(cfg, tmp_path, monkeypatch):
    e, t, _ = _scenario(cfg, tmp_path, RESOLVERS["resolved"], {"app.py": _replace(1, "base\n")},
                        {"app.py": _replace(1, "feature\n")})
    e.merge(t)
    settle(e)
    monkeypatch.setattr(Engine, "merge", lambda self, t: False)

    def die(*a, **k):
        raise Killed
    with monkeypatch.context() as m:
        m.setattr(e, "_record_pair", die)  # the branch has the merge commit, the note does not know yet
        with pytest.raises(Killed):
            e.check_runs()
    e = make_engine(cfg, RESOLVERS["resolved"])
    e.sweep_run_copies()
    assert not [ev for ev in e.store.events_of_kind("notice") if "could not save" in ev["message"]]
    assert e.board.get(t.id).body.count("merge conflict solved (resolver)") == 1
