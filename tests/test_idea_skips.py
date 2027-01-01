"""Ideas koi skips: one line per pass, the count in the digest (T-359)."""
import datetime as dt

from koi import digest, fixed_values, idea_skips
from koi.autoideas import Finding
from koi.store import Store
from test_engine import make_engine

NOW = dt.datetime(2026, 12, 25, 12, 0, tzinfo=dt.timezone.utc)


def lines(store):
    return [r["message"] for r in store.events_of_kind("idea_skipped")][::-1]


def ideas(n):
    return [Finding(source="brain", key=f"k{i}", title=f"Idea {i}") for i in range(n)]


def test_35_skips_in_one_pass_are_one_line_and_an_unchanged_pass_none(cfg, monkeypatch):
    monkeypatch.setattr(fixed_values, "IDEAS_MAX_OPEN", 0)
    e = make_engine(cfg, lambda role, spec: None)
    assert e.file_ideas(ideas(35)) == [None] * 35
    e.file_ideas(ideas(35))
    assert lines(e.store) == ["35 ideas skipped: open cap reached"]
    e.file_ideas(ideas(36))
    assert lines(e.store)[1:] == ["36 ideas skipped: open cap reached"]
    out = digest.render(digest.build(cfg, e.store, e.board))
    assert "\n36 ideas skipped: open cap reached" in out


def test_a_filed_idea_leaves_the_count(cfg, monkeypatch):
    monkeypatch.setattr(fixed_values, "IDEAS_MAX_OPEN", 0)
    e = make_engine(cfg, lambda role, spec: None)
    e.file_ideas(ideas(2))
    monkeypatch.setattr(fixed_values, "IDEAS_MAX_OPEN", 1)
    made = e.file_ideas(ideas(2))
    assert made[0] and not made[1]
    assert idea_skips.since(e.store, NOW - dt.timedelta(days=999)) == "1 idea skipped: open cap reached"


def test_passes_side_by_side_new_reason_and_an_hour(cfg):
    s = Store(cfg.db_path)
    at = lambda m: NOW + dt.timedelta(minutes=m)  # noqa: E731
    assert idea_skips.record(s, {"a": "capped_open"}, now=at(0)) and idea_skips.record(s, {"b": "capped_open"}, now=at(1))
    assert not idea_skips.record(s, {"a": "capped_open"}, now=at(10))
    assert not idea_skips.record(s, {"b": "capped_open"}, now=at(11))
    assert idea_skips.record(s, {"a": "capped_day", "b": "capped_open"}, now=at(20))
    assert not idea_skips.record(s, {"a": "capped_day"}, now=at(79))
    assert idea_skips.record(s, {"a": "capped_day"}, now=at(80))
    assert lines(s)[2] == "2 ideas skipped: 1 daily cap reached, 1 open cap reached"


def test_count_since_and_old_ideas_forgotten(cfg):
    s = Store(cfg.db_path)
    idea_skips.record(s, {"a": "suppressed"}, now=NOW)
    assert idea_skips.since(s, NOW) == "1 idea skipped: dropped before"
    assert idea_skips.since(s, NOW + dt.timedelta(minutes=1)) == ""
    idea_skips.record(s, {"b": "capped_open"}, now=NOW + dt.timedelta(days=8))
    assert '"a"' not in s.get(idea_skips.STATE_KEY)
    s.set(idea_skips.STATE_KEY, "broken")
    assert idea_skips.since(s, NOW) == "" and idea_skips.record(s, {"b": "capped_open"}, now=NOW)
