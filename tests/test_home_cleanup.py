"""Housekeeping of ~/.koi and Docker: the job `home_cleanup` (T-153)."""
from __future__ import annotations

import datetime as dt
import gzip
import sqlite3
import subprocess

import pytest

from koi import config as config_mod, home_cleanup, jobs, paths, run_folders
from koi.runners import containers
from tests.test_engine import make_engine
from tests.test_run_folders import NOW, add, ticket

RUN = subprocess.run
LATER = dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=1)


class Docker:
    """Answers `docker ps`, `rm` and `image prune`, and keeps the commands."""

    def __init__(self, rows=(), reclaimed="0B", code=0):
        self.rows, self.reclaimed, self.code, self.calls = rows, reclaimed, code, []

    def __call__(self, cmd, **kw):
        if cmd[0] == "git":  # the branch step (T-541); the patch replaces subprocess.run for every module
            return RUN(cmd, **kw)
        assert cmd[0] == "docker"
        self.calls.append(cmd[1:])
        out = "\n".join("\t".join(r) for r in self.rows) if cmd[1] == "ps" else ""
        if cmd[1] == "image":
            out = f"Deleted Images:\ndeleted: sha256:1\n\nTotal reclaimed space: {self.reclaimed}\n"
        return subprocess.CompletedProcess(cmd, self.code, out, "")

    @property
    def removed(self):
        return [c[-1] for c in self.calls if c[0] == "rm"]


@pytest.fixture
def docker(monkeypatch):
    d = Docker()
    monkeypatch.setattr(containers.subprocess, "run", d)
    return d


@pytest.fixture
def engine(cfg):
    cfg.runner.kind = "local"
    return make_engine(cfg, lambda role, spec: None)


def bloat(db, keep=0):
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE big (x)")
    con.executemany("INSERT INTO big VALUES (?)", [("x" * 1000,)] * 3000)
    con.execute("DELETE FROM big WHERE rowid > ?", (keep,))
    con.commit()
    con.close()


# ------------------------------------------------------------------ databases and log
def test_vacuum_gives_free_space_back_and_keeps_the_rows(tmp_path):
    db = tmp_path / "x.db"
    bloat(db, keep=5)
    before = db.stat().st_size
    assert home_cleanup.vacuum(db) == before - db.stat().st_size > 2_000_000
    assert sqlite3.connect(db).execute("SELECT count(*) FROM big").fetchone() == (5,)
    assert home_cleanup.vacuum(db) == 0 == home_cleanup.vacuum(tmp_path / "none.db")
    assert not (tmp_path / "none.db").exists()


def test_a_database_in_use_is_reported_and_the_rest_still_runs(engine, monkeypatch):
    bloat(engine.cfg.db_path)
    monkeypatch.setattr(home_cleanup, "LOG_MAX", 10)
    log = paths.log_file()
    log.parent.mkdir(parents=True)
    log.write_text("x" * 100)
    monkeypatch.setattr(home_cleanup.sqlite3, "connect", lambda *a, **k: (_ for _ in ()).throw(
        sqlite3.OperationalError("database is locked")))
    text = home_cleanup.job(engine.cfg, LATER)
    assert "koi.log rotated (100 B)" in text and "compacting koi.db failed: database is locked" in text


def test_log_rotates_under_an_open_writer(tmp_path, monkeypatch):
    monkeypatch.setattr(home_cleanup, "LOG_MAX", 10)
    log = tmp_path / "koi.log"
    with log.open("a") as fh:
        for n in range(5):
            fh.write(f"round {n} is long enough\n")
            fh.flush()
            assert home_cleanup.rotate_log(log) > 10
        fh.write("short\n")
    assert log.read_bytes() == b"short\n" and home_cleanup.rotate_log(log) == 0
    assert sorted(p.name for p in tmp_path.iterdir()) == ["koi.log", "koi.log.1.gz", "koi.log.2.gz", "koi.log.3.gz"]
    assert gzip.open(tmp_path / "koi.log.1.gz").read() == b"round 4 is long enough\n"


# ------------------------------------------------------------------ size limit
@pytest.fixture
def listed(engine, monkeypatch):
    """The engine's project as the only one of the machine, with its state folder under KOI_HOME."""
    monkeypatch.setattr(config_mod, "projects", lambda: ["test"])
    monkeypatch.setattr(config_mod, "load", lambda name, with_secrets=True: engine.cfg)
    monkeypatch.setattr(paths, "home", lambda: engine.cfg.runs_dir)
    return engine


def test_limit_deletes_the_oldest_closed_runs_first(listed):
    done, dropped, open_ = ticket(listed), ticket(listed, "dropped"), ticket(listed, "in_progress")
    new, old, older = add(listed, done, 5)[1], add(listed, done, 20)[1], add(listed, dropped, 30)[1]
    fresh, kept = add(listed, done, 0.5)[1], add(listed, open_, 50)[1]
    size = run_folders.disksize.tree_bytes(paths.home())
    one = run_folders.disksize.tree_bytes(new)
    assert home_cleanup.limit_size(0, NOW, LATER) == "" == home_cleanup.limit_size(size, NOW, LATER)
    text = home_cleanup.limit_size(size - one - 1, NOW, LATER)
    assert text.startswith(f"2 run folders of {dropped}, {done} deleted (") and "over" not in text
    assert new.exists() and not old.exists() and not older.exists()
    text = home_cleanup.limit_size(1, NOW, LATER)
    assert text.startswith(f"1 run folder of {done} deleted") and "nothing more may be deleted" in text
    assert fresh.exists() and kept.exists() and not new.exists()


def test_limit_never_takes_a_running_run_and_survives_a_broken_project(listed, monkeypatch):
    wd = add(listed, ticket(listed), 5, status="running")[1]
    old = add(listed, ticket(listed), 5)[1]

    def load(name, with_secrets=True):
        if name == "broken":
            raise ValueError("bad yaml")
        return listed.cfg
    monkeypatch.setattr(config_mod, "projects", lambda: ["broken", "test"])
    monkeypatch.setattr(config_mod, "load", load)
    home_cleanup.limit_size(1, NOW, LATER)
    assert wd.exists() and not old.exists()


# ------------------------------------------------------------------ Docker
def test_only_stopped_containers_nobody_uses_are_removed(docker, monkeypatch):
    monkeypatch.setattr(containers, "_process_alive", lambda pid: pid == "77")
    docker.rows = [("old", "exited", "i1", "1"), ("half", "created", "i1", "1"), ("works", "running", "i1", "1"),
                   ("held", "paused", "i1", "1"), ("other-koi", "exited", "i2", "77"),
                   ("command", "created", containers.INSTANCE, "1")]
    containers.claim("command", "own", "check")
    try:
        assert containers.remove_stopped("own") == ["old", "half"] == docker.removed
    finally:
        containers.release("command")
    assert docker.calls[0][:4] == ["ps", "-a", "--filter", "label=koi.owner=own"]
    assert "label=koi.job=" not in " ".join(docker.calls[0])


def test_only_untagged_koi_images_are_pruned(docker):
    assert containers.prune_images() == ""
    docker.reclaimed = "1.2GB"
    assert containers.prune_images() == "1.2GB"
    assert docker.calls[-1] == ["image", "prune", "--force", "--filter", "label=koi.code", "--filter", "until=24h"]
    docker.code = 1
    assert containers.prune_images() == "" and containers.remove_stopped("own") == []


def test_job_with_docker_and_without(engine, docker):
    docker.rows, docker.reclaimed = [("a", "exited", "i", "")], "2GB"
    assert home_cleanup.job(engine.cfg, LATER) == "nothing to clean up" and not docker.calls
    engine.cfg.runner.kind = "docker"
    assert home_cleanup.job(engine.cfg, LATER) == "1 stopped container removed; old agent images removed (2GB)"


# ------------------------------------------------------------------ the job and doctor
def test_job_waits_for_agents_and_runs_while_paused(engine):
    engine.cfg.jobs.disabled = [n for n in jobs.REGISTRY if n != "home_cleanup"]
    engine.store.set("paused", "1")
    rid = engine.store.add_run(ticket(engine), "tester", "haiku")
    assert jobs.run_due(engine) is None
    engine.store.update_run(rid, status="finished")
    assert jobs.run_due(engine) == "home_cleanup: ok: nothing to clean up"


def test_doctor_warns_only_over_the_limit(engine, monkeypatch):
    gcfg = config_mod.GlobalConfig()
    monkeypatch.setattr(config_mod, "load_global", lambda: gcfg)
    (check,) = home_cleanup.doctor_check()
    assert check.ok and check.detail.endswith("no limit (home_max_gb)")
    paths.home().mkdir(parents=True, exist_ok=True)
    (paths.home() / "x").write_text("x" * 5000)
    gcfg.home_max_gb = 0.000001
    assert not home_cleanup.doctor_check()[0].ok
