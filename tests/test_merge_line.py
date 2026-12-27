"""The merge queue in the snapshot: who is in line, in which order, and what each ticket waits for (T-446)."""
import json

from test_merge_queue import _engine, _ticket

from koi import merge_queue


def _snap(e):
    return json.loads(e.store.get("queue"))


def _line(e):
    return [(x["pos"], x["id"], x["stage"], x["blocked_by"]) for x in _snap(e)["merge_queue"]]


def test_build_orders_by_stage_then_rank():
    def item(tid, stage, rank):
        return {"id": tid, "title": "", "stage": stage, "rank": rank, "text": "", "blocked_by": []}
    line = merge_queue.build([item("T-2", "waiting_merge", (5,)), item("T-4", "merging", (9,)),
                              item("T-5", "landing", (9,)), item("T-6", "waiting_merge", (1,))])
    assert [(x["pos"], x["id"]) for x in line] == list(enumerate(["T-5", "T-4", "T-6", "T-2"], 1))
    assert merge_queue.build([]) == []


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
