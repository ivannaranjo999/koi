from __future__ import annotations

import os
import sqlite3
import tarfile
from pathlib import Path

import pytest

from koi import doctor, migrate, paths
from koi.cli import main
from koi.store import Store


@pytest.fixture
def old(tmp_path, monkeypatch):
    home = tmp_path / "koihome"
    monkeypatch.setenv("KOI_HOME", str(home))
    home.mkdir()
    (home / "config.yaml").write_text("limits: {}\n")
    (home / "state.json").write_text("{}")
    (home / "global.db").write_text("")
    (home / "koi.log").write_text("log\n")
    (home / "requests").mkdir()
    (home / "requests" / "r1.json").write_text("{}")
    for n in ("alpha", "beta"):
        d = home / n
        (d / "board" / "handoffs").mkdir(parents=True)
        (d / "board" / "T-001.md").write_text(f"ticket {n}\n")
        (d / "roles").mkdir()
        (d / "roles" / "x.md").write_text("r")
        (d / "koi.yaml").write_text(f"name: {n}\n")
        (d / "runs" / "00001-T-001-programmer").mkdir(parents=True)
        s = Store(d / "koi.db")
        rid = s.add_run("T-001", "programmer", "m")
        s.update_run(rid, status="finished", workdir=str(d / "runs" / "00001-T-001-programmer"))
        s.db.close()
    (home / "alpha" / ".env").write_text("CLAUDE_CODE_OAUTH_TOKEN=sekret\nGITHUB_TOKEN=gh\n")
    (home / "beta" / ".env").write_text("CLAUDE_CODE_OAUTH_TOKEN=other\n")
    return home


def test_migrate_moves_everything(old):
    logs = []
    assert migrate.detect()
    assert migrate.migrate(logs.append)
    h = old
    assert (h / "config/koi.yaml").read_text() == "limits: {}\n"
    assert (h / "config/projects/alpha.yaml").exists() and (h / "config/projects/beta.yaml").exists()
    assert (h / "projects/alpha/board/T-001.md").read_text() == "ticket alpha\n"
    assert (h / "projects/beta/roles/x.md").exists()
    assert (h / "state/projects/alpha/runs/00001-T-001-programmer").is_dir()
    assert (h / "state/koi.db").exists() and (h / "state/state.json").exists()
    assert (h / "state/requests/r1.json").exists() and (h / "state/logs/koi.log").exists()
    assert not (h / "alpha").exists() and not migrate.detect()
    db = sqlite3.connect(h / "state/projects/alpha/koi.db")
    wd = db.execute("SELECT workdir FROM runs").fetchone()[0]
    assert wd == str(h / "state/projects/alpha/runs/00001-T-001-programmer")
    sec = h / "config/secrets.env"
    assert sec.read_text() == "CLAUDE_CODE_OAUTH_TOKEN=sekret\n" and sec.stat().st_mode & 0o777 == 0o600
    a = h / "config/projects/alpha.env"
    assert a.read_text() == "GITHUB_TOKEN=gh\n" and a.stat().st_mode & 0o777 == 0o600
    assert "CLAUDE_CODE_OAUTH_TOKEN=other" in (h / "config/projects/beta.env").read_text()
    tars = list((h / "state").glob("backup-*.tar.gz"))
    assert len(tars) == 1 and tars[0].stat().st_mode & 0o777 == 0o600
    with tarfile.open(tars[0]) as t:
        names = t.getnames()
    assert "config.yaml" in names and "alpha/.env" in names and not any("board" in n for n in names)
    assert any(m.startswith("moved ") for m in logs) and not any("sekret" in m for m in logs)
    assert not migrate.migrate(logs.append)  # idempotent


def test_refuses_live_pid(old):
    (old / "koi.pid").write_text(str(os.getppid()))
    with pytest.raises(migrate.MigrationError):
        migrate.migrate(lambda m: None)
    assert (old / "config.yaml").exists() and not (old / "state").exists()


def _add_running(home, handle, workdir=None):
    s = Store(home / "alpha" / "koi.db")
    rid = s.add_run("T-002", "planner", "m")
    if handle is not None:
        s.update_run(rid, handle=handle, workdir=workdir)
    s.db.close()
    return rid


def test_refuses_running_run(old, monkeypatch):
    monkeypatch.setattr(migrate, "_handle_alive", lambda handle, workdir: True)
    _add_running(old, "pid:1")
    with pytest.raises(migrate.MigrationError, match="Wait until it finishes"):
        migrate.migrate(lambda m: None)
    assert (old / "alpha" / "board").exists() and not (old / "config").exists()


def test_stale_running_row_does_not_block(old):
    """koi crashed mid-run (no koi.pid, run process gone): migrate, leave the row for the engine."""
    wd = old / "alpha" / "runs" / "00002-T-002-planner"
    wd.mkdir()
    gone = _add_running(old, "pid:999999999", str(wd))
    never = _add_running(old, None)  # crashed before the run started
    logs = []
    assert migrate.migrate(logs.append)
    db = sqlite3.connect(old / "state/projects/alpha/koi.db")
    rows = {r[0]: r[1:] for r in db.execute("SELECT id, status, outcome, workdir FROM runs")}
    assert rows[gone] == ("running", None, str(old / "state/projects/alpha/runs/00002-T-002-planner"))
    assert rows[never][:2] == ("interrupted", "host_restart")
    assert sum("left running" in m for m in logs) == 2


def test_handle_alive(tmp_path, monkeypatch):
    assert not migrate._handle_alive(None, None)
    assert not migrate._handle_alive("pid:999999999", None)
    assert not migrate._handle_alive(f"pid:{os.getpid()}", None)  # pytest is not run.sh: reused pid
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "exit_code").write_text("0")
    assert not migrate._handle_alive("pid:1", str(tmp_path))  # finished: exit code written

    class P:
        returncode, stdout = 0, "true\n"
    monkeypatch.setattr(migrate.subprocess, "run", lambda *a, **k: P())
    assert migrate._handle_alive("koi-run-5", None)
    P.stdout = "false\n"
    assert not migrate._handle_alive("koi-run-5", None)

    def no_docker(*a, **k):
        raise FileNotFoundError("docker")
    monkeypatch.setattr(migrate.subprocess, "run", no_docker)
    assert not migrate._handle_alive("koi-run-5", None)


def test_conflict_stops_without_moving(old):
    (old / "config").mkdir()
    (old / "config" / "koi.yaml").write_text("mine")
    with pytest.raises(migrate.MigrationError, match="already exists"):
        migrate.migrate(lambda m: None)
    assert (old / "config.yaml").exists() and (old / "alpha" / "koi.yaml").exists()


def test_cli_migrates_and_writes_readme(old, capsys):
    (old / "koi.pid").write_text(str(os.getppid()))
    assert main(["status"]) == 1
    assert "still running" in capsys.readouterr().err
    (old / "koi.pid").unlink()
    main(["status"])
    assert (old / "config/koi.yaml").exists()
    assert (old / "README.md").read_text() == migrate.README


def test_doctor_flags_leftovers(old, cfg_for_doctor=None):
    checks = doctor.check_layout(None)
    assert checks and not checks[0].ok and not checks[0].required and "koi up" in checks[0].fix
    migrate.migrate(lambda m: None)
    assert doctor.check_layout(None) == []


def test_down_skips_hook_and_stops_old_koi(old, monkeypatch, capsys):
    import signal

    from koi import cli

    alive = {4242}
    sent = []

    def fake_kill(pid, sig):
        if pid not in alive:
            raise ProcessLookupError
        if sig:
            sent.append((pid, sig))
            alive.discard(pid)

    monkeypatch.setattr(os, "kill", fake_kill)
    monkeypatch.setattr(cli.time, "sleep", lambda s: None)
    (old / "koi.pid").write_text("4242")
    assert main(["status"]) == 1
    err = capsys.readouterr().err
    assert "still running" in err and "koi down" in err
    assert main(["down"]) == 0  # not refused by the migration hook, finds the old pid file
    assert sent == [(4242, signal.SIGTERM)]
    assert (old / "config.yaml").exists() and not (old / "config").exists()  # down does not migrate


def test_doctor_cli_reports_leftovers_without_migrating(old, capsys):
    assert main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "old ~/.koi layout" in out and "koi up" in out
    assert (old / "config.yaml").exists() and (old / "alpha" / "koi.yaml").exists()
    assert not (old / "config").exists() and not (old / "state").exists()


def test_migrate_moves_brain_and_unknown_project_items(old):
    a = old / "alpha"
    for name in ("brain", "brain-pending", "notes"):
        (a / name).mkdir()
        (a / name / "f.md").write_text(name)
    (a / "extra.txt").write_text("x")
    migrate.migrate(lambda m: None)
    for name in ("brain", "brain-pending", "notes"):
        assert (old / "projects/alpha" / name / "f.md").read_text() == name
    assert (old / "projects/alpha/extra.txt").exists()
    assert not a.exists()
    assert not migrate.migrate(lambda m: None)


def test_brain_only_folder_moves_to_future_project(old):
    (old / "futureproj" / "brain").mkdir(parents=True)
    (old / "futureproj" / "brain" / "Brief.md").write_text("b")
    assert migrate.unknown_leftovers(old) == [("futureproj", "`koi up` migrates it to projects/futureproj/brain")]
    migrate.migrate(lambda m: None)
    assert (old / "projects/futureproj/brain/Brief.md").read_text() == "b"
    assert not (old / "futureproj").exists()


def test_brain_only_folder_alone_is_detected(tmp_path, monkeypatch):
    home = tmp_path / "h"
    monkeypatch.setenv("KOI_HOME", str(home))
    (home / "p" / "brain-pending").mkdir(parents=True)
    (home / "p" / "brain-pending" / "n.md").write_text("n")
    assert migrate.detect()
    assert migrate.migrate(lambda m: None)
    assert (home / "projects/p/brain-pending/n.md").exists() and not (home / "p").exists()
    assert not migrate.detect() and not migrate.migrate(lambda m: None)


def test_regenerated_files_do_not_block(old):
    (old / "state/logs").mkdir(parents=True)
    (old / "state/state.json").write_text('{"new": 1}')
    (old / "state/koi.pid").write_text("999999999")
    (old / "state/logs/koi.log").write_text("new log\n")
    (old / "koi.pid").write_text("999999999")
    assert migrate.migrate(lambda m: None)
    assert (old / "state/state.json").read_text() == '{"new": 1}'
    assert not (old / "state.json").exists() and not (old / "koi.pid").exists()
    assert (old / "state/logs/koi.log").read_text() == "new log\n"
    assert (old / "state/logs/koi.log.pre-migration").read_text() == "log\n"
    assert (old / "config/koi.yaml").exists()


def test_brain_conflict_refuses_without_moving(old):
    (old / "alpha/brain").mkdir()
    (old / "projects/alpha/brain").mkdir(parents=True)
    (old / "state").mkdir()
    (old / "state/state.json").write_text("new")
    with pytest.raises(migrate.MigrationError, match="already exists"):
        migrate.migrate(lambda m: None)
    assert (old / "alpha/brain").exists() and (old / "state.json").exists() and (old / "config.yaml").exists()
    assert (old / "koi.log").exists()


def test_doctor_lists_unknown_items(tmp_path, monkeypatch):
    home = tmp_path / "h"
    monkeypatch.setenv("KOI_HOME", str(home))
    for n in ("config", "projects", "state", "venv"):
        (home / n).mkdir(parents=True)
    (home / "README.md").write_text("r")
    assert doctor.check_layout(None) == []
    (home / "stray").mkdir()
    (home / "stray" / "x").write_text("x")
    (home / "old.txt").write_text("x")
    checks = doctor.check_layout(None)
    assert len(checks) == 1 and not checks[0].required and not checks[0].ok
    assert "stray" in checks[0].detail and "old.txt" in checks[0].detail and "projects/<name>/" in checks[0].fix
