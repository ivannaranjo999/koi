"""T-523: the supervisor watches running agents, tells the owner once and saves the warnings for every surface."""

import datetime as dt
import json

import pytest

from conftest import RunState
from engine_helpers import make_engine
from koi import feed, run_warnings
from koi.board import Board
from koi.engine_parts import run_watch
from koi.store import Store
from koi.views import status
from koi.web import api_activity, common

from test_run_signals import answer, edit, use



def loop(key):
    return [e for i in range(3) for e in (use(f"{key}{i}", "Bash", {"command": "cat a.txt"}), answer(f"{key}{i}"))]


LOOP = loop("c")


class Watched:
    """One run that goes on, a clock and what the owner was told."""

    def __init__(self, cfg, role="programmer"):
        self.cfg, self.told = cfg, []
        self.start_engine()
        t = self.e.board.create("A", "text", status="in_progress", role="programmer")
        self.rid = self.e.start_run(t, role)
        self.tid, run = t.id, self.e.store.run(self.rid)
        self.path = self.e.cfg.runs_dir / run["workdir"] / "out" / "stream.jsonl"
        self.path.write_text("")
        self.began = dt.datetime.fromisoformat(run["started_at"])

    def start_engine(self):
        self.e = make_engine(self.cfg, lambda role, spec: None)
        self.e.runner.poll = lambda handle, workdir: RunState(True, None)
        self.e.notify = lambda text, tid=None, **k: self.told.append((tid, k.get("kind"), text, k.get("short")))

    def write(self, *events):
        with self.path.open("a") as f:
            f.writelines(json.dumps(e) + "\n" for e in events)

    def look(self, minutes):
        run_watch.tick(self.e, self.began + dt.timedelta(minutes=minutes))
        return [w["code"] for w in run_warnings.of_run(run_warnings.saved(self.e.store), self.rid)]


@pytest.fixture
def w(cfg):
    return Watched(cfg)


def test_a_loop_is_told_once_also_after_a_restart(w):
    w.write(*LOOP)
    assert w.look(1) == ["same_command"]
    assert w.look(2) == ["same_command"] and len(w.told) == 1
    tid, kind, text, short = w.told[0]
    assert (tid, kind) == (w.tid, "run_warning") and "koi lets it go on" in text
    assert short.startswith(f"! {w.tid}: Same command 3 times")
    since = run_warnings.of_run(run_warnings.saved(w.e.store), w.rid)[0]["since"]
    w.start_engine()
    assert w.look(3) == ["same_command"] and len(w.told) == 1
    assert run_warnings.of_run(run_warnings.saved(w.e.store), w.rid)[0]["since"] == since


def test_a_warning_that_ends_disappears_and_is_not_told_again(w):
    w.write(*LOOP)
    w.look(1)
    w.write(*edit("e", "/work/repo/a.py"))
    assert w.look(2) == []
    w.write(*loop("d"))
    assert w.look(3) == ["same_command"] and len(w.told) == 1


def test_an_unchanged_transcript_is_not_read_again(w, monkeypatch):
    reads, real = [], feed.read
    monkeypatch.setattr(run_watch.feed, "read", lambda path: reads.append(path) or real(path))
    w.write(use("t", "Bash", {"command": "pytest -q"}))
    assert w.look(1) == []
    assert w.look(10.4) == [] and w.look(11) == ["no_output"] and len(reads) == 1
    assert "still running: pytest -q" in w.told[0][2]
    w.write(answer("t", "1 passed in 600s"))
    assert w.look(12) == [] and len(reads) == 2


def test_it_looks_at_most_every_30_seconds(w):
    w.look(1)
    w.write(*LOOP)
    assert w.look(1.4) == [] and w.look(1.5) == ["same_command"]


def test_no_change_counts_from_the_last_edit(w):
    w.write(*edit("e", "/work/repo/a.py"))
    w.look(5)
    w.write(use("r", "Read", {"file_path": "/work/repo/a.py"}))
    assert w.look(24) == []
    w.write(answer("r"))
    assert w.look(25) == ["no_change"]


def test_a_reviewer_need_not_change_files_and_zero_turns_the_rules_off(cfg):
    assert Watched(cfg, "reviewer").look(30) == ["no_output"]
    cfg.limits.warn_quiet_min = cfg.limits.warn_no_change_min = 0
    w = Watched(cfg)
    assert w.look(500) == [] and w.told == []


def test_a_run_that_ended_is_dropped_without_a_message(w):
    w.write(*LOOP)
    w.e.store.update_run(w.rid, status="failed", outcome="failed")
    assert w.look(1) == [] and w.told == []
    assert run_warnings.saved(w.e.store) == {}


def test_a_run_that_cannot_be_read_hides_no_other(w, monkeypatch):
    t = w.e.board.create("B", "text", status="in_progress", role="programmer")
    other = w.e.start_run(t, "programmer")
    out = w.e.cfg.runs_dir / w.e.store.run(other)["workdir"] / "out" / "stream.jsonl"
    out.write_text("".join(json.dumps(e) + "\n" for e in LOOP))
    w.write(*LOOP)
    real = feed.read

    def read(path):
        if path == w.path:
            raise RuntimeError("bad")
        return real(path)

    monkeypatch.setattr(run_watch.feed, "read", read)
    w.look(1), w.look(2)
    assert [x[0] for x in w.told] == [t.id]
    assert len(w.e.store.events_of_kind("run_watch_error")) == 1  # not every time it looks


def test_the_loop_watches_and_an_error_never_stops_it(w, monkeypatch):
    w.write(*LOOP)
    w.e.tick()
    assert [x[1] for x in w.told if x[1] == "run_warning"] == ["run_warning"]
    monkeypatch.setattr(run_watch, "tick", lambda engine: 1 / 0)
    w.e.tick()
    assert "ZeroDivisionError" in w.e.store.events_of_kind("run_watch_error")[0]["message"]


def test_the_run_view_and_koi_status_show_it(w, monkeypatch):
    monkeypatch.setattr(common, "load_project", lambda name: w.cfg)
    assert api_activity.run_feed("demo", w.rid)["warnings"] == []
    w.write(*LOOP)
    w.look(1)
    got = api_activity.run_feed("demo", w.rid)["warnings"]
    assert [x["text"] for x in got] == ["Same command 3 times, no edit between: cat a.txt"]
    monkeypatch.setattr(status.textfmt, "width", lambda: 120)
    store = Store(w.cfg.db_path)
    row = {"id": w.tid, "ticket": w.tid, "role": "programmer", "ai": True, "activity": f"run:{w.rid}"}
    store.set("queue", json.dumps({"running": [row]}))
    board = Board.for_config(w.cfg)
    assert "running programmer ! looping" in status.work(store, board, [], True)
    assert "looping" not in status.work(store, board, [], False)  # koi is stopped
    store.set("queue", json.dumps({"running": [{**row, "activity": "run:99"}]}))
    assert "looping" not in status.work(store, board, [], True)  # the next run of the ticket
    w.e.store.update_run(w.rid, status="failed", outcome="failed")
    assert api_activity.run_feed("demo", w.rid)["warnings"] == []
