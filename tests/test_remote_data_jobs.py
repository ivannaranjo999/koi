"""Fetches of `data.remote` in `koi job`, `koi todo`, `koi status` and `koi doctor`, and their notice (T-498)."""
import datetime as dt
import json
import subprocess
import sys
from types import SimpleNamespace

import pytest

from koi import cli, config, doctor, ops, remote_data, remote_data_config, remote_data_doctor, remote_data_jobs, routines
from koi.board import Board
from koi.store import Store

from test_engine_remote_data import engine, finish, refetch

OLD = "2026-12-20T09:00:00+00:00"
WHEN = "2026-12-23T10:00:00+00:00"
BATCH = "ssh -o BatchMode=yes srv 'cat x' > \"$KOI_DATA_DIR/x\""


@pytest.fixture
def proj(repo, monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    assert cli.main(["init", str(repo), "--name", "p", "--runner", "local"]) == 0
    sources = remote_data_config.parse({"stats": {"run": "true"}, "db": {"run": "true", "every_hours": 1}})
    load = config.load

    def with_sources(*a, **kw):
        cfg = load(*a, **kw)
        cfg.remote_data = sources
        return cfg

    monkeypatch.setattr(config, "load", with_sources)
    return with_sources("p")


def koi(*argv):
    return cli.main(["-p", "p", *argv])


def fail(cfg, name="stats", finished=WHEN, fetched=OLD, **extra):
    store = Store(cfg.db_path)
    failure = {"result": "exit code 3", "output": "boom here", "finished": finished}
    remote_data.save(store, name, {"state": "failed", "open": True, "started": finished, "duration_s": 2.0,
                                   "fetched": fetched, "failure": failure, **failure, **extra})
    store.event("remote_data_error", f"{name}: exit code 3; the last good copy stays in use\nboom here")
    return store


def test_ls_and_show(proj, capsys):
    fail(proj)
    capsys.readouterr()
    assert koi("job", "ls", "--json") == 0
    rows = {r["name"]: r for r in json.loads(capsys.readouterr().out)}
    stats, db = rows["data-stats"], rows["data-db"]
    assert (stats["kind"], stats["chip"], stats["schedule"]) == ("data", "failing", "every 24 hours")
    assert stats["next_run"] == "2026-12-24T10:00:00+00:00"
    assert (db["schedule"], db["last_run"], db["next_run"], db["last_ok"], db["chip"]) == ("every hour", None, None, None, "ok")
    assert set(rows["brain_upkeep"]) == set(stats)
    assert koi("job", "ls") == 0
    line = next(x for x in capsys.readouterr().out.splitlines() if x.startswith("data-stats "))
    assert "x failed" in line
    assert koi("job", "show", "data-stats") == 0
    out = capsys.readouterr().out
    assert "HISTORY" in out and "stats: exit code 3" in out and "boom" not in out


@pytest.mark.parametrize("verb", ["show", "run"])
def test_unknown_source(proj, capsys, verb):
    assert koi("job", verb, "data-nope") == 1
    assert "unknown data source 'nope' (data sources: stats, db)" in capsys.readouterr().err


def test_run_queues_once_and_starts_nothing(proj, capsys, monkeypatch):
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: pytest.fail("a process was started"))
    store = Store(proj.db_path)
    assert koi("job", "run", "data-stats") == 0
    assert "koi is not running: it fetches when koi starts" in capsys.readouterr().out
    assert remote_data.pending_request(store, "stats", {}) and remote_data.load(store, "stats") == {}
    assert koi("job", "run", "data-stats") == 1 and "already queued" in capsys.readouterr().err
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: 42)
    assert koi("job", "run", "data-db") == 0 and "within seconds" in capsys.readouterr().out
    remote_data.save(store, "db", {"state": "running"})
    assert koi("job", "run", "data-db") == 1 and "already running" in capsys.readouterr().err


def test_todo_status_show_done(proj, capsys):
    store, board = fail(proj), Board.for_config(proj)
    capsys.readouterr()
    assert koi("todo") == 0
    out = capsys.readouterr().out
    assert out.count("F-stats") == 1 and "fetching stats failed: exit code 3" in out
    assert koi("todo", "-v") == 0
    out = capsys.readouterr().out
    assert "agents keep using the copy from Sun 09:00" in out and "koi job run data-stats" in out
    assert koi("status") == 0
    out = capsys.readouterr().out
    assert "needs you 1" in out and "fetching stats failed" in out and "koi job run data-stats" in out
    text = ops.status_text(proj, store, board, False)  # Telegram's /status
    assert "DATA F-stats [blocks nothing: no ticket waits for it] fetching stats failed: exit code 3  (koi job run data-stats)" in text
    assert koi("todo", "show", "data", "f-STATS") == 0
    out = capsys.readouterr().out
    assert "boom here" in out and "2026-12-23 10:00" in out and "2026-12-20 09:00" in out
    assert koi("todo", "apply", "DATA", "F-stats") == 1
    assert "nothing to apply; to fetch again: koi job run data-stats" in capsys.readouterr().err
    assert koi("todo", "done", "DATA", "F-stats") == 0
    assert remote_data_jobs.failures(proj, store) == []
    assert remote_data.pending_request(store, "stats", {}) is None
    assert koi("todo", "done", "DATA", "F-stats") == 1
    fail(proj, finished="2026-12-23T11:00:00+00:00")  # a later failure shows again
    assert len(remote_data_jobs.failures(proj, store)) == 1


def test_no_copy_yet_running_retry_and_old_state(proj):
    store = fail(proj, fetched=None, state="running", result="", output="")
    row = remote_data_jobs.failures(proj, store)[0]  # stays while koi tries again
    assert row["why"] == "agents have no copy yet" and row["what"].endswith("exit code 3") and row["output"] == "boom here"
    fail(proj, failure=None)  # as v0.11.0 saved it
    assert remote_data_jobs.failures(proj, store)[0]["what"].endswith("exit code 3")
    proj.remote_data = {}
    assert remote_data_jobs.failures(proj, store) == [] and remote_data_jobs.rows(proj, store) == []
    with pytest.raises(ValueError, match="no data.remote"):
        remote_data_jobs.queue(proj, store, "data-stats", False)


def test_dashboard_run_reads_state_json(proj, monkeypatch):
    from koi.kai import inside

    monkeypatch.setattr(inside, "supervisor_pid", lambda: 1)
    assert "within seconds" in routines.run(SimpleNamespace(cfg=proj, store=Store(proj.db_path)), "data-stats")


def test_one_notice_per_new_failure(cfg, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-very-secret")
    e = engine(cfg, stats="echo sk-very-secret row; exit 3")

    def told():
        return [r["message"] for r in e.store.events_of_kind("notice") if "fetching" in r["message"]]

    def rows():
        return remote_data_jobs.failures(e.cfg, e.store)

    e.remote_data_tick()
    finish(e)
    assert len(told()) == 1 and "agents have no copy yet" in told()[0] and "job run data-stats" in told()[0]
    assert "row" not in told()[0] and rows()[0]["output"] == "*** row"
    refetch(e)  # a retry of the same open failure
    assert len(told()) == 1 and len(rows()) == 1
    remote_data_jobs.dismiss(e.cfg, e.store, "F-stats")
    assert rows() == []
    refetch(e)  # fails again after it was dismissed
    assert len(told()) == 2 and len(rows()) == 1
    e.cfg.remote_data = remote_data_config.parse({"stats": {"run": 'echo 1 > "$KOI_DATA_DIR/a"'}})
    refetch(e)
    assert rows() == [] and len(told()) == 2
    e.cfg.remote_data = remote_data_config.parse({"stats": {"run": "exit 4"}})
    refetch(e)
    assert len(told()) == 3 and "agents keep using the copy from 20" in told()[0]


@pytest.mark.parametrize("command, asks", [
    (BATCH, False), ("ssh srv true", True), ("/usr/bin/ssh srv true", True), (f"{BATCH} && scp srv:/x .", True),
    ("scp -oBatchMode=yes srv:/x . && " + BATCH, False), ("x=$(ssh srv date)", True), ("rsync -e ssh srv:/x .", True),
    ("rsync -e 'ssh -o BatchMode=yes' srv:/x .", False), ("cp ~/.ssh /tmp", False), ("ssh-keygen -l", False), ("true", False)])
def test_may_ask(command, asks):
    assert remote_data_doctor.may_ask(command) is asks


def test_doctor_warns_and_runs_nothing(proj, monkeypatch):
    for call in ("run", "Popen"):
        monkeypatch.setattr(subprocess, call, lambda *a, **kw: pytest.fail("a process was started"))
    proj.remote_data = remote_data_config.parse({"stats": {"run": "ssh srv secret-query"}})
    store = Store(proj.db_path)
    fresh = remote_data.now()
    remote_data.save(store, "stats", {"state": "ok", "fetched": (fresh - dt.timedelta(hours=47)).isoformat()})
    assert len(remote_data_doctor.check_remote_data(proj)) == 1  # only BatchMode
    fail(proj, fetched=(fresh - dt.timedelta(hours=49)).isoformat())
    current = remote_data.source_dir("p", "stats") / "current"
    current.mkdir(parents=True)
    (current / "big").write_bytes(b"x" * (1024 * 1024 + 1))
    proj.runner.mount_copy_max_mb = 1
    checks = remote_data_doctor.check_remote_data(proj)
    text = "\n".join(c.detail for c in checks)
    assert len(checks) == 4 and not any(c.ok or c.required for c in checks) and "secret-query" not in text
    for part in ("last fetch failed: exit code 3", "older than 48 h", "without BatchMode=yes", "over 1 MB"):
        assert part in text
    proj.remote_data = {}
    assert remote_data_doctor.check_remote_data(proj) == []


def test_doctor_includes_the_check(proj, monkeypatch):
    monkeypatch.setattr(remote_data_doctor, "check_remote_data", lambda cfg: [doctor.Check("remote data", False, "seen")])
    for name in ("local_probe.checks", "parity.runtime_checks"):
        monkeypatch.setattr(f"koi.{name}", lambda cfg: [])
    for name in [n for n in vars(doctor) if n.startswith("check_")]:
        monkeypatch.setattr(doctor, name, lambda cfg: [])
    assert "seen" in [c.detail for c in doctor.run_checks(proj)]
