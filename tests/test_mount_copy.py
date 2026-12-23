"""Snapshots never write to the originals, and one bad path never fails or hangs a run."""
import os
import sqlite3
import subprocess

import pytest

from koi import config as config_mod, mount_copy, mounts


@pytest.fixture
def run(tmp_path):
    """prepare(paths) in a fresh run folder of an empty repo."""
    repo, work = tmp_path / "repo", tmp_path / "work"
    for d in (repo, work / "repo"):
        d.mkdir(parents=True)
        subprocess.run(["git", "init", "-q"], cwd=d, check=True, capture_output=True)

    def go(*paths):
        return mounts.prepare(work, work / "repo", mounts.normalize([str(p) for p in paths], repo),
                              config_mod.RunnerConfig())
    go.repo, go.work = repo, work
    return go


def _db(path, rows=3, wal=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    if wal:
        con.execute("pragma journal_mode=wal")
    con.execute("create table t(a)")
    con.executemany("insert into t values (?)", [(i,) for i in range(rows)])
    con.commit()
    return con


def _rows(path):
    con = sqlite3.connect(path)
    try:
        return con.execute("select count(*) from t").fetchone()[0]
    finally:
        con.close()


def _tree(folder):
    return {str(p.relative_to(folder)): p.read_bytes() if p.is_file() else None for p in folder.rglob("*")}


@pytest.mark.parametrize("wal", [False, True])
@pytest.mark.parametrize("name", ["C# data", "what?mode=rwc", "x%41y"])
def test_special_characters_in_names(run, tmp_path, name, wal):
    data = tmp_path / "data"
    _db(data / name / f"{name}.db", wal=wal).close()
    before = _tree(data)
    single, folder = run(data / name / f"{name}.db", data / name)
    assert (single.mode, single.method) == ("snapshot", "sqlite-backup")
    assert folder.mode == "snapshot" and folder.method.endswith("+sqlite-backup")
    assert _rows(single.target) == _rows(folder.target / f"{name}.db") == 3
    assert _tree(data) == before


def test_failed_read_only_open_recovers_the_copy(run, tmp_path, monkeypatch):
    data = tmp_path / "data"
    con = _db(data / "live.db", wal=True)  # the rows are only in the -wal file
    before = _tree(data)
    real, opened = sqlite3.connect, []

    def connect(target, *a, **kw):
        opened.append(str(target))
        if "mode=ro" in str(target):
            raise sqlite3.OperationalError("unable to open database file")
        return real(target, *a, **kw)
    monkeypatch.setattr(mount_copy.sqlite3, "connect", connect)
    [p] = run(data / "live.db")
    monkeypatch.undo()
    assert _tree(data) == before
    con.close()
    assert p.mode == "snapshot" and _rows(p.target) == 3
    assert [o for o in opened if str(data) in o] == [(data / "live.db").as_uri() + "?mode=ro"]
    assert os.listdir(p.target.parent) == ["live.db"]


def test_open_wal_database_is_left_alone(run, tmp_path):
    db = tmp_path / "data" / "live.db"
    con = _db(db, wal=True)
    before, names = db.read_bytes(), sorted(os.listdir(db.parent))
    [p] = run(db)
    assert db.read_bytes() == before and sorted(os.listdir(db.parent)) == names
    con.close()
    assert p.method == "sqlite-backup" and _rows(p.target) == 3


def test_leftover_wal_without_shm(run, tmp_path):
    """What a crashed program leaves: the rows are in the -wal, and nothing may be created beside it."""
    con = _db(tmp_path / "live" / "a.db", wal=True)
    data = tmp_path / "data"
    data.mkdir()
    for name in ("a.db", "a.db-wal"):
        (data / name).write_bytes((tmp_path / "live" / name).read_bytes())
    con.close()
    (data / "a.db").chmod(0o444)
    before = _tree(data)
    [p] = run(data / "a.db")
    assert p.mode == "snapshot" and _rows(p.target) == 3 and _tree(data) == before


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no FIFOs here")
def test_fifo_does_not_hang(run, tmp_path):
    data = tmp_path / "data"
    _db(data / "a.db").close()
    os.mkfifo(data / "pipe")
    assert mount_copy._is_sqlite(data / "pipe") is False
    [p] = run(data)
    assert p.mode == "snapshot" and _rows(p.target / "a.db") == 3


@pytest.mark.parametrize("in_repo", [False, True])
def test_a_bad_path_becomes_read_only_and_the_rest_is_copied(run, tmp_path, in_repo):
    base = run.repo if in_repo else tmp_path
    bad = base / "bad"
    (bad / "sub").mkdir(parents=True)
    (bad / "sub" / "broken.db").write_bytes(mount_copy.SQLITE_MAGIC + b"secret garbage" * 300)
    (bad / "sub" / "note.txt").write_text("x")
    (bad / "sub").chmod(0o555)  # `cp -a` keeps this in the copy, which must still be removed
    _db(base / "good.db").close()
    broken, good = run(bad, base / "good.db")
    (bad / "sub").chmod(0o755)
    assert (broken.mode, broken.method, broken.target, broken.agent_rel) == ("ro", "mount", bad, None)
    assert broken.note.startswith("could not be copied (") and "secret" not in broken.note
    assert not (run.work / ("repo" if in_repo else "data") / "bad").exists()
    assert good.mode == "snapshot" and _rows(good.target) == 3


def test_corrupt_single_database(run, tmp_path):
    db = tmp_path / "broken.db"
    db.write_bytes(mount_copy.SQLITE_MAGIC + b"garbage" * 300)
    [p] = run(db)
    assert p.mode == "ro" and p.note == "could not be copied (DatabaseError), mounted read-only"
    assert os.listdir(run.work / "data") == []
