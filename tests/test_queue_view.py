"""`koi get tickets --queue` as short words (T-490)."""
import re

import pytest

from koi import queue, textfmt


def _reason(code, clears="", **data):
    return {"code": code, "text": f"long sentence about {code}", "clears_when": clears, "data": data}


def _group(code, ids, clears="", **data):
    return {"code": code, "entries": [{"id": i, "reasons": [_reason(code, clears, **data)]} for i in ids]}


MANY = [f"T-{n:03d}" for n in range(100, 130)]


@pytest.mark.parametrize("columns", [80, 120])
def test_many_tickets_wrap_whole_and_each_reason_stands_once(monkeypatch, columns):
    monkeypatch.setattr(textfmt, "width", lambda: columns)
    out = queue.render_text({"waiting": [_group("tool_gate", MANY, "a tester is free"),
                                         _group("depends_on", ["T-200"], "T-9 is done", deps=["T-009"])]})
    assert re.findall(r"T-1\d\d", out) == MANY
    assert out.count("tool budget") == 1 and "long sentence" not in out and "T-009" in out
    assert max(len(line) for line in out.splitlines()) <= columns
    assert ("STARTS WHEN" in out) == (columns == 120)


def test_the_global_reason_stands_once_in_the_header(monkeypatch):
    monkeypatch.setattr(textfmt, "width", lambda: 120)
    out = queue.render_text({"now": {"agents_used": 0, "agents_max": 2,
                                     "limit": {"code": "paused", "text": "Paused by you."}},
                             "waiting": [_group("paused", ["T-1", "T-2"], "until you resume (koi resume)")]})
    assert out.splitlines()[0] == "agents -- 0/2  paused: by you"
    assert out.count("by you") == 1 and out.count("paused") == 1
    assert any(line.split()[:4] == ["held", "2", "T-1", "T-2"] for line in out.splitlines())


def test_merge_line_and_snapshot_of_an_older_koi(monkeypatch):
    monkeypatch.setattr(textfmt, "width", lambda: 80)
    line = [{"id": "T-1", "stage": "merging"}, {"id": "T-2", "stage": "waiting_merge", "blocked_by": ["T-1"]}]
    snap = {"merge_queue": line, "waiting": [_group("merge_lane", ["T-2"]), _group("approval", ["T-3"])]}
    out = queue.render_text(snap)
    assert "MERGING  T-1 > merging, then T-2" in out
    assert out.count("T-2") == 1 and "you: OK" in out
