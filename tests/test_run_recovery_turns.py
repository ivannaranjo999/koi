"""koi is killed while it finishes a run that used all its turns, and the event every ended run leaves (T-517)."""

import pytest

from engine_helpers import _planned, make_engine
from koi import codesize, ops, run_recovery
from koi.engine_parts.common import MAX_CONTINUATIONS
from test_engine_runs import _max_turns_script
from test_run_recovery import _conflict, _kill, _merge_all, _started, agent


def _ended(e):
    return [ev["message"] for ev in e.store.events_of_kind("run_finished")]


@pytest.mark.parametrize("where", ["event", "verdict"])
def test_the_last_continuation_still_fails_after_a_kill(cfg, monkeypatch, where):
    """Deciding "too often" resets the counters it is based on: a second look must not say "continue"."""
    e = make_engine(cfg, _max_turns_script())
    t = e.board.update(_planned(e).id, continuations=MAX_CONTINUATIONS)
    e.start_run(t, "programmer")
    target, name = (run_recovery, "finished_event") if where == "event" else (e, "_fail")
    _kill(monkeypatch, target, name, e.check_runs)
    e = make_engine(cfg, agent)
    e.sweep_run_copies()
    assert (e.store.runs(t.id)[0]["outcome"], e.board.get(t.id).meta["attempts"]) == ("max_turns", 1)


def test_a_continued_run_leaves_one_event(cfg, monkeypatch):
    e, tid = _started(cfg, _max_turns_script())
    _kill(monkeypatch, run_recovery, "finished_event", e.check_runs, after=True)
    e = make_engine(cfg, agent)
    e.sweep_run_copies()
    assert e.board.get(tid).meta["continuations"] == 1
    assert _ended(e) == [f"programmer run {e.store.runs(tid)[0]['id']}: max_turns_continue ($0.10)"]


def test_a_run_that_ended_on_a_ticket_a_person_took_leaves_the_same_event(cfg):
    e, tid = _started(cfg)
    ops.mark_done(e.cfg, e.store, e.board, tid, "marked done")
    e.check_runs()
    assert _ended(e) == [f"programmer run {e.store.runs(tid)[0]['id']}: success ($0.01)"]


def test_a_resolver_run_leaves_the_same_event(cfg, tmp_path):
    e, t, _ = _conflict(cfg, tmp_path)
    e.merge(t)
    _merge_all(e)
    assert _ended(e) == [f"resolver run {e.store.runs(t.id)[0]['id']}: success ($0.01)"]


def test_the_size_note_is_decided_once(cfg, monkeypatch):
    e, tid = _started(cfg)
    monkeypatch.setattr(codesize, "growth", lambda *a: [codesize.Finding("feature.py", 390, 450, 400, True)])
    _kill(monkeypatch, e, "_pass", e.check_runs)
    e = make_engine(cfg, agent)
    e.sweep_run_copies()
    assert e.board.get(tid).status == "review"
    assert len([d for d in e.store.decisions(tid) if d["kind"] == "size"]) == 1
