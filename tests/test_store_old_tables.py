"""Databases of older koi versions may hold tables this version no longer uses."""

import sqlite3

from koi.store import Store


def tables(path) -> set[str]:
    with sqlite3.connect(path) as db:
        return {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def test_a_database_with_the_old_issue_map_opens_and_keeps_it(tmp_path):
    path = tmp_path / "koi.db"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE issue_map (ticket_id TEXT PRIMARY KEY, number INTEGER)")
        db.execute("INSERT INTO issue_map VALUES ('T-1', 7)")
    store = Store(path)
    store.event("merge", "T-1 merged", "T-1")
    assert [e["message"] for e in store.events(5)] == ["T-1 merged"]
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT * FROM issue_map").fetchall() == [("T-1", 7)]


def test_a_new_database_has_no_issue_map(tmp_path):
    Store(tmp_path / "koi.db")
    assert "issue_map" not in tables(tmp_path / "koi.db")
