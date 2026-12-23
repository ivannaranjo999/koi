"""The merge queue in the snapshot: who is in line, in which order, and what each ticket waits for (T-446)."""
import json

from conftest import settle
from test_merge_queue import _check, _engine, _ready, _ticket, _wait

from koi import merge_queue, queue


def _snap(e):
    return json.loads(e.store.get("queue"))


def _line(e):
    return [(x["pos"], x["id"], x["stage"], x["blocked_by"]) for x in _snap(e)["merge_queue"]]


def _finish(e, gates, *tids):
    for tid in tids:
        gates._gate(tid).set()
    settle(e)


def test_build_orders_by_stage_then_rank():
    def item(tid, stage, rank):
        return {"id": tid, "title": "", "stage": stage, "rank": rank, "text": "", "blocked_by": []}
    line = merge_queue.build([item("T-1", "waiting_check", (0,)), item("T-2", "waiting_merge", (5,)),
                              item("T-3", "checking", (9,)), item("T-4", "merging", (9,)),
                              item("T-5", "landing", (9,)), item("T-6", "waiting_merge", (1,))])
    assert [(x["pos"], x["id"]) for x in line] == list(enumerate(["T-5", "T-4", "T-3", "T-6", "T-2", "T-1"], 1))
    assert merge_queue.build([]) == []


def test_one_running_two_waiting_and_the_next_start_is_the_first_unblocked(cfg):
    e, gates = _engine(cfg, max_checks=1)
    c = _ticket(e, priority=3)
    a, b = _ticket(e, "shared.py", 1, priority=1), _ticket(e, "shared.py", 25, priority=2)
    _check(e, a)
    _wait(e, gates, 1)
    _check(e, c)
    _check(e, b)
    e.tick()
    snap = _snap(e)
    assert _line(e) == [(1, a, "checking", []), (2, b, "waiting_check", [a]), (3, c, "waiting_check", [])]
    assert [r["id"] for r in snap["running"]] == [a]  # a check that only waits is not running
    assert snap["unexplained"] == []
    text = queue.render_text(snap)
    rows = text.split("MERGE QUEUE\n")[1].split("\n\n")[0].splitlines()[1:]
    assert [r.split()[:2] for r in rows] == [["1", a], ["2", b], ["3", c]]
    e.cfg.limits.max_checks = 2
    e.resume_checks()
    _wait(e, gates, 2)
    assert gates.started == [a, c]
    _finish(e, gates, a, b, c)


def test_held_merge_names_its_check_and_goes_before_waiting_checks(cfg):
    e, gates = _engine(cfg, max_checks=1)
    running, held = _ticket(e, "shared.py", 1), _ticket(e, "shared.py", 25)
    waits = _ticket(e, priority=1)
    _check(e, running)
    _wait(e, gates, 1)
    assert not _ready(e, held)
    _check(e, waits)
    e.tick()
    assert _line(e) == [(1, running, "checking", []), (2, held, "waiting_merge", [running]),
                        (3, waits, "waiting_check", [])]
    assert "waits for the full check of" in _snap(e)["merge_queue"][1]["text"]
    _finish(e, gates, running, waits)


def test_check_waiting_carries_its_number_in_both_places(cfg):
    e, gates = _engine(cfg, max_checks=2)
    a, b = _ticket(e), _ticket(e)
    _check(e, a)
    _wait(e, gates, 1)
    e._refreshing[b] = {"branch": f"koi/{b}", "remote": None}  # its branch is being updated: no check yet
    _check(e, b)
    e.schedule()
    e.save_queue_snapshot()
    want = "waits for the full check, number 2 in the merge queue"
    snap = _snap(e)
    assert snap["merge_queue"][1]["text"] == want
    group = next(g for g in snap["waiting"] if g["code"] == "check_waiting")
    assert group["entries"][0]["reasons"][0]["text"] == want
    e._refreshing.clear()
    _finish(e, gates, a, b)


def test_stages_and_a_parked_merge_goes_after_a_clean_one(cfg):
    e, _ = _engine(cfg)
    parked, clean, merging, landing = (_ticket(e) for _ in range(4))
    for tid in (parked, clean, merging, landing):
        e.board.update(tid, status="ready_to_merge")
    e._parked_merge[parked] = {"why": "conflict"}
    e._merges[merging] = {"members": [merging]}
    e._landing = landing
    e.save_queue_snapshot()
    line = _line(e)
    assert [(x[1], x[2]) for x in line] == [(landing, "landing"), (merging, "merging"), (clean, "waiting_merge"),
                                            (parked, "waiting_merge")]
    assert line[2][3] == [landing]
    e._merges.clear()
    e._landing = None
