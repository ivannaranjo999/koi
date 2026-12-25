"""Deploys in `koi job ls|show|run`, `koi todo` and `koi status` (T-462)."""
import json
import subprocess
import sys

import pytest

from koi import cli, config, deploy_config, deploy_jobs, deploys, ops, routines
from koi.board import Board
from koi.store import Store


@pytest.fixture
def proj(repo, monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    assert cli.main(["init", str(repo), "--name", "p", "--runner", "local"]) == 0
    real = config.load("p")
    envs = deploy_config.parse({"dev": {"run": "true", "after": "merge"}, "prod": {"run": "true", "after": "release"}})
    load = config.load

    def with_deploys(*a, **kw):
        cfg = load(*a, **kw)
        cfg.deploy = envs
        return cfg

    monkeypatch.setattr(config, "load", with_deploys)
    return with_deploys(real.name)


def koi(*argv):
    return cli.main(["-p", "p", *argv])


def fail(cfg, env="dev", finished="2026-12-23T10:00:00+00:00"):
    store = Store(cfg.db_path)
    deploys.save(store, env, {"state": "failed", "open": True, "result": "exit code 3", "sha": "abcdef1234", "tag": "",
                              "started": finished, "finished": finished, "duration_s": 2.0, "output": "boom here",
                              "log": "/tmp/x.log"})
    store.event("deploy", f"deploy-{env}: failed: exit code 3")
    return store


def test_ls_and_show(proj, capsys):
    fail(proj)
    capsys.readouterr()
    assert koi("job", "ls", "--json") == 0
    rows = {r["name"]: r for r in json.loads(capsys.readouterr().out)}
    assert rows["deploy-dev"]["kind"] == "deploy" and rows["deploy-dev"]["chip"] == "failing"
    assert rows["deploy-prod"]["schedule"] == "after a release" and rows["deploy-prod"]["last_ok"] is None
    assert set(rows["brain_upkeep"]) == set(rows["deploy-dev"])
    assert koi("job", "ls") == 0
    line = next(x for x in capsys.readouterr().out.splitlines() if x.startswith("deploy-dev "))
    assert "x failed" in line
    assert koi("job", "show", "deploy-dev") == 0
    out = capsys.readouterr().out
    assert "HISTORY" in out and "deploy-dev: failed: exit code 3" in out


@pytest.mark.parametrize("verb", ["show", "run"])
def test_unknown_environment(proj, capsys, verb):
    assert koi("job", verb, "deploy-nope") == 1
    assert "unknown environment 'nope' (deploy environments: dev, prod)" in capsys.readouterr().err


def test_run_queues_once_and_starts_nothing(proj, capsys, monkeypatch):
    def boom(*a, **kw):
        raise AssertionError("a process was started")

    store = Store(proj.db_path)
    monkeypatch.setattr(subprocess, "Popen", boom)
    assert koi("job", "run", "deploy-dev") == 0
    assert "koi is not running: it deploys when koi starts" in capsys.readouterr().out
    first = store.get("deploy_request:dev")
    assert first and deploys.load(store, "dev") == {}
    assert koi("job", "run", "deploy-dev") == 1
    assert "already queued" in capsys.readouterr().err
    assert store.get("deploy_request:dev") == first


def test_run_while_koi_runs(proj, capsys, monkeypatch):
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: 42)
    assert koi("job", "run", "deploy-dev") == 0
    assert "deploy-dev queued: koi starts it within seconds" in capsys.readouterr().out
    deploys.save(Store(proj.db_path), "prod", {"state": "running"})
    assert koi("job", "run", "deploy-prod", "--yes") == 1
    assert "already running" in capsys.readouterr().err


def test_release_environment_asks(proj, capsys, monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda *_: "n")
    store = Store(proj.db_path)
    assert koi("job", "run", "deploy-prod") == 1
    assert store.get("deploy_request:prod") is None
    assert koi("job", "run", "deploy-prod", "--yes") == 0 and store.get("deploy_request:prod")
    assert koi("job", "run", "deploy-dev") == 0  # after: merge does not ask


def test_todo_status_show_done(proj, capsys):
    store = fail(proj)
    board = Board.for_config(proj)
    capsys.readouterr()
    assert koi("todo") == 0
    out = capsys.readouterr().out
    assert "DEPLOY" in out and "deploy to dev failed: exit code 3" in out
    assert koi("todo", "-v") == 0 and "koi job run deploy-dev" in capsys.readouterr().out
    assert koi("status") == 0
    out = capsys.readouterr().out
    assert "x deploy to dev failed: exit code 3   koi job run deploy-dev" in out and "needs you 1" in out
    assert "DEPLOY dev [blocks nothing: no ticket waits for it] deploy to dev failed" in ops.status_text(proj, store, board, False)
    assert koi("todo", "show", "deploy", "dev") == 0
    out = capsys.readouterr().out
    assert "abcdef1" in out and "boom here" in out and "/tmp/x.log" in out
    assert koi("todo", "apply", "DEPLOY", "dev") == 1
    assert koi("todo", "done", "DEPLOY", "dev") == 0
    assert deploy_jobs.failures(proj, store) == [] and store.get("deploy_request:dev") is None
    assert koi("todo", "done", "DEPLOY", "dev") == 1
    assert "no failed deploy 'dev'" in capsys.readouterr().err
    fail(proj, finished="2026-12-23T11:00:00+00:00")  # a new failure shows again
    assert [f["id"] for f in deploy_jobs.failures(proj, store)] == ["dev"]
    deploys.save(store, "dev", {**deploys.load(store, "dev"), "state": "ok", "open": False})  # a later success
    assert deploy_jobs.failures(proj, store) == []


def test_unknown_todo_environment(proj, capsys):
    assert koi("todo", "show", "DEPLOY", "nope") == 1
    assert "no failed deploy 'nope'" in capsys.readouterr().err


def test_no_deploys_no_rows(proj):
    store = fail(proj)
    proj.deploy = {}
    board = Board.for_config(proj)
    assert deploy_jobs.rows(proj, store) == [] and deploy_jobs.failures(proj, store) == []
    assert "DEPLOY" not in ops.status_text(proj, store, board, False)
    with pytest.raises(ValueError, match="no commands.deploy"):
        deploy_jobs.queue(proj, store, "deploy-dev", False)


def test_dashboard_run_reads_state_json(proj, monkeypatch):
    from types import SimpleNamespace

    from koi.kai import inside

    monkeypatch.setattr(inside, "supervisor_pid", lambda: 1)
    engine = SimpleNamespace(cfg=proj, store=Store(proj.db_path))
    assert "within seconds" in routines.run(engine, "deploy-dev")
