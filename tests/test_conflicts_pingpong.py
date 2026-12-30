"""T-308: ping-pong detection between tickets that keep conflicting on the same files."""

import json

from conftest import git
from test_engine import make_engine
from test_merge_parked import _clean_ticket

from koi import conflicts, fixed_values
from koi.conflicts import pingpong, prune_pairs, record_pair


def test_a_single_conflict_is_no_pair():
    s = record_pair({}, "T-2", "T-1", ["app.py"])
    assert s["T-1|T-2"]["n"] == 1 and pingpong(s) == []


def test_second_conflict_on_overlapping_files_flags_the_pair():
    s = record_pair(record_pair({}, "T-2", "T-1", ["a.py", "b.py"]), "T-1", "T-2", ["b.py"])
    assert pingpong(s) == [("T-1", "T-2", ["a.py", "b.py"])]


def test_disjoint_files_start_over_and_self_pairs_are_ignored():
    s = record_pair(record_pair({}, "T-1", "T-2", ["a.py"]), "T-1", "T-2", ["z.py"])
    assert pingpong(s) == [] and s["T-1|T-2"]["files"] == ["z.py"]
    assert record_pair({}, "T-1", "T-1", ["a.py"]) == {}


def test_prune_drops_pairs_with_both_members_done():
    s = {"T-1|T-2": {"n": 2, "files": ["a"]}, "T-3|T-4": {"n": 2, "files": ["a"]}}
    assert list(prune_pairs(s, {"T-2"})) == ["T-1|T-2"]
    assert conflicts.pair_key("T-9", "T-1") == "T-1|T-9"


def _flag(e, a, b, files=("app.py",)):
    e.store.set("conflict_pairs", json.dumps({conflicts.pair_key(a, b): {"n": 2, "files": list(files)}}))


def test_engine_counts_pairs_and_flags_at_two(cfg):
    e = make_engine(cfg, lambda *a: None)
    e._record_pair("T-2", ["T-1"], ["app.py"])
    assert conflicts.pingpong(e._pairs_state()) == []
    e._record_pair("T-2", ["T-1", "T-2"], ["app.py"])
    assert [(a, b) for a, b, _ in conflicts.pingpong(e._pairs_state())] == [("T-1", "T-2")]


def test_pair_lands_as_group_and_new_work_is_held_then_released(cfg, monkeypatch):
    e = make_engine(cfg, lambda *a: None)
    (cfg.repo / "base.txt").write_text("x\n")  # the clean tickets branch from HEAD~1
    git("add", ".", cwd=cfg.repo)
    git("commit", "-q", "-m", "base", cwd=cfg.repo)
    a, b = _clean_ticket(e, cfg, "A"), _clean_ticket(e, cfg, "B")
    c = _clean_ticket(e, cfg, "C")
    monkeypatch.setattr(fixed_values, "MAX_MERGING", 9)
    cfg.billing.max_parallel = 5
    _flag(e, a.id, b.id)
    group, waiting = e.ship_group(a)
    assert {m.id for m in group} == {a.id, b.id} and waiting == []
    assert e.ship_group(c)[0] == [c]
    ids = [t.id for t in e._merge_order("origin/main")]
    assert abs(ids.index(a.id) - ids.index(b.id)) == 1
    assert "ships_with" not in a.path.read_text()
    # new work on the pair's files waits; unrelated or touch-less work does not
    held = e.board.create("Held", status="planned", role="programmer", touches=["app.py"])
    other = e.board.create("Other", status="planned", role="programmer", touches=["docs/*.md"])
    free = e.board.create("Free", status="planned", role="programmer")
    ids = [t.id for t, _ in e.candidates()]
    assert held.id not in ids and other.id in ids and free.id in ids
    assert any("ping-pong" in d["reason"] for d in e.store.decisions(held.id))
    for t in (a, b):
        e.board.update(t.id, status="done")
    assert held.id in [t.id for t, _ in e.candidates()]
    assert e._pingpong_pairs() == [] and e.store.get("conflict_pairs") is None
