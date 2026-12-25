"""Remote data driven by the engine loop (T-497): fetches, failures, restarts, the copy of a run. Local commands only."""
import datetime as dt
import json
import time

import pytest

from koi import deploy_process, remote_data, remote_data_config

from engine_helpers import happy_agent, late_pid, make_engine

GOOD = "printf 'a,b\\n' > \"$KOI_DATA_DIR/stats.csv\""


def no_agent(role, spec):
    raise AssertionError("no agent expected")


def engine(cfg, script=no_agent, **sources):
    cfg.remote_data = remote_data_config.parse({n: s if isinstance(s, dict) else {"run": s} for n, s in sources.items()})
    return make_engine(cfg, script)


def change(e, **sources):
    e.cfg.remote_data = remote_data_config.parse({n: {"run": s} for n, s in sources.items()})


def folder(e, name="stats"):
    return remote_data.source_dir(e.cfg.name, name)


def state(e, name="stats"):
    return remote_data.load(e.store, name)


def wait(e, until, timeout=20):
    end = time.monotonic() + timeout
    while True:
        e.remote_data_tick()
        if until():
            return
        assert time.monotonic() < end, (state(e), events(e))
        time.sleep(0.02)


def finish(e, name="stats"):
    wait(e, lambda: state(e, name).get("state") in ("ok", "failed"))
    return state(e, name)


def refetch(e, name="stats"):
    remote_data.request(e.store, name, "you")
    e.remote_data_tick()
    return finish(e, name)


def shift(e, hours, name="stats", key="started"):
    s = state(e, name)
    s[key] = (remote_data.now() - dt.timedelta(hours=hours)).isoformat()
    remote_data.save(e.store, name, s)


def events(e, *kinds):
    return [r["message"] for k in kinds or ("remote_data", "remote_data_error") for r in e.store.events_of_kind(k)]


def current(e, name="stats", file="stats.csv"):
    return (folder(e, name) / "current" / file).read_text()


# ------------------------------------------------------------------ fetches
def test_first_fetch_then_every_hours_then_on_request(cfg, tmp_path):
    count = tmp_path / "count"
    e = engine(cfg, stats=f"echo x >> {count}; cp {count} \"$KOI_DATA_DIR/stats.csv\"; pwd > \"$KOI_DATA_DIR/pwd\"")
    e.store.set("paused", "1")  # needs no AI
    e.tick()
    assert state(e)["state"] in ("running", "ok")
    assert finish(e)["fetched"] and current(e) == "x\n"
    assert current(e, file="pwd").strip() == str(cfg.repo.resolve())
    for _ in range(3):
        e.remote_data_tick()
    assert count.read_text() == "x\n"
    shift(e, 25)
    e.remote_data_tick()
    finish(e)
    assert current(e) == "x\nx\n"
    refetch(e)
    e.remote_data_tick()
    assert current(e) == "x\nx\nx\n" == count.read_text()
    assert events(e) == ["stats: fetched"] * 3
    assert sorted(p.name for p in folder(e).iterdir()) == ["current", "run"]


@pytest.mark.parametrize("bad, why", [
    ("echo half > \"$KOI_DATA_DIR/stats.csv\"; echo no route; exit 3", "exit code 3"),
    ("true", "wrote no files"),
    ("rm -r \"$KOI_DATA_DIR\"", "wrote no files"),
])
def test_a_failure_keeps_the_last_copy_and_waits(cfg, bad, why):
    e = engine(cfg, stats=GOOD)
    good = finish(e)["fetched"]
    change(e, stats=bad)
    s = refetch(e)
    assert s["state"] == "failed" and s["open"] and why in s["result"] and s["fetched"] == good
    assert current(e) == "a,b\n" and not (folder(e) / "new").exists()
    e.remote_data_tick()
    assert state(e) == s  # not again at every tick
    (error,) = events(e, "remote_data_error")
    assert why in error and "last good copy stays" in error
    change(e, stats=GOOD)
    assert refetch(e)["open"] is False


def test_timeout_stops_the_whole_group(cfg):
    e = engine(cfg, stats="echo x > \"$KOI_DATA_DIR/x\"; sleep 60 & sleep 60")
    wait(e, lambda: deploy_process.running(folder(e) / "run", "fetch"))
    assert state(e)["state"] == "running"
    shift(e, 1)
    e.remote_data_tick()
    assert state(e)["result"] == "timed out after 15 min" and not (folder(e) / "new").exists()
    assert not deploy_process.running(folder(e) / "run", "fetch")
    assert "there is no copy yet" in events(e)[0]


def test_one_at_a_time_and_a_request_goes_first(cfg):
    e = engine(cfg, a="sleep 0.3; echo > \"$KOI_DATA_DIR/x\"", b=GOOD, c=GOOD)
    remote_data.request(e.store, "c", "you")
    e.remote_data_tick()
    assert [bool(state(e, n)) for n in "abc"] == [False, False, True]
    finish(e, "c")
    wait(e, lambda: state(e, "a"))
    assert state(e, "a")["state"] == "running" and not state(e, "b")
    finish(e, "b")
    assert state(e, "a")["state"] == "ok"


def test_secrets_stay_out_of_command_and_output(cfg, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-very-secret")
    e = engine(cfg, stats="env > \"$KOI_DATA_DIR/stats.csv\"")
    finish(e)
    assert "KOI_DATA_DIR" in current(e) and "sk-very-secret" not in current(e)
    change(e, stats="echo sk-very-secret; exit 1")
    assert refetch(e)["output"] == "***"
    assert "sk-very-secret" not in "".join(events(e)) + json.dumps(state(e))


# ------------------------------------------------------------------ restarts and settings
def test_a_restart_follows_the_running_command(cfg, tmp_path):
    count, go = tmp_path / "count", tmp_path / "go"
    run = f"echo x >> {count}; until [ -e {go} ]; do sleep 0.02; done; {GOOD}"
    e = engine(cfg, stats=run)
    wait(e, lambda: count.exists())
    again = engine(cfg, stats=run)
    again.remote_data_tick()
    assert state(again)["state"] == "running"
    go.touch()
    assert finish(again)["state"] == "ok" and current(again) == "a,b\n"
    assert count.read_text() == "x\n"


def test_a_koi_killed_after_the_swap_does_not_call_it_a_failure(cfg):
    e = engine(cfg, stats=GOOD)
    finish(e)
    s = state(e)
    remote_data.save(e.store, "stats", {**s, "state": "running", "swapping": True, "fetched": None})
    e.remote_data_tick()
    assert state(e)["state"] == "ok" and state(e)["fetched"] == s["started"] and current(e) == "a,b\n"


def test_a_pid_written_while_koi_looks_is_not_an_interruption(cfg, tmp_path, monkeypatch):
    go = tmp_path / "go"
    e = engine(cfg, stats=f"until [ -e {go} ]; do sleep 0.02; done; {GOOD}")
    e.remote_data_tick()
    late_pid(monkeypatch, folder(e) / "run", "fetch")
    for _ in range(2):  # the look without a pid, then the one with it
        e.remote_data_tick()
        assert (state(e)["state"], state(e)["result"]) == ("running", "")
    go.touch()
    assert finish(e)["state"] == "ok" and events(e) == ["stats: fetched"]


def test_a_lost_command_is_a_failure(cfg):
    e = engine(cfg, stats=GOOD)
    remote_data.save(e.store, "stats", {"state": "running", "started": remote_data.now().isoformat(), "timeout_min": 15})
    remote_data.set_known(e.store, ["stats"])
    e.remote_data_tick()
    assert state(e)["state"] == "running"  # it may just be starting
    shift(e, 0.1)
    e.remote_data_tick()
    assert "interrupted" in state(e)["result"]


def test_a_removed_source_is_deleted_after_its_command_ended(cfg, tmp_path):
    go = tmp_path / "go"
    e = engine(cfg, stats=f"until [ -e {go} ]; do sleep 0.02; done; {GOOD}")
    wait(e, lambda: deploy_process.running(folder(e) / "run", "fetch"))
    change(e)
    e.remote_data_tick()
    assert folder(e).is_dir() and state(e)["state"] == "running"
    go.touch()
    wait(e, lambda: not folder(e).exists())
    assert state(e) == {} and remote_data.known(e.store) == []


def test_never_raises_and_says_an_error_once(cfg, monkeypatch):
    e = engine(cfg, stats=GOOD)
    monkeypatch.setattr(remote_data, "known", lambda store: 1 / 0)
    e.remote_data_tick()
    e.remote_data_tick()
    assert events(e) == ["ZeroDivisionError: division by zero"]


# ------------------------------------------------------------------ runs
def run_once(e):
    seen = {}

    def script(role, spec):
        if "spec" not in seen:
            ctx = spec.workdir / "ctx"
            seen.update(spec=spec, prompt=(ctx / "prompt.md").read_text(),
                        listing=(ctx / "data.md").read_text() if (ctx / "data.md").exists() else None,
                        ctx="".join(p.read_text() for p in ctx.rglob("*") if p.is_file()))
            copy = spec.workdir / "data" / "stats" / "stats.csv"
            if copy.exists():
                seen["copy"] = copy.read_text()
                copy.write_text("changed by the agent")
        happy_agent(role, spec)

    e.runner.script = script
    e.board.create("thing", body="do it")
    e.tick()
    e.tick()
    return seen


@pytest.mark.parametrize("configured", [None, []])
def test_a_run_gets_its_own_copy(cfg, configured):
    cfg.runner.mounts = configured
    e = engine(cfg, stats="true secret-host; " + GOOD, later="exit 1")
    finish(e)
    finish(e, "later")
    shift(e, 30, key="fetched")
    seen = run_once(e)
    when = remote_data.copies(cfg, e.store)[0].fetched
    root = seen["spec"].workdir
    assert seen["copy"] == "a,b\n" and current(e) == "a,b\n" and not (root / "data").exists()
    assert f"stats | {root}/data/stats | copy of remote data, fetched {when}; changes are lost" in seen["listing"]
    assert "later | (not available) | not fetched yet" in seen["listing"]
    assert "original on the host" not in seen["listing"] and str(folder(e)) not in seen["ctx"]
    assert "secret-host" not in seen["ctx"] + json.dumps(seen["spec"].env)
    assert seen["spec"].mounts == [] and "ctx/data.md (copies; changes never reach the original)" in seen["prompt"]


def test_a_run_does_not_wait_for_a_fetch(cfg, tmp_path):
    go = tmp_path / "go"
    e = engine(cfg, stats=f"until [ -e {go} ]; do sleep 0.02; done; {GOOD}")
    e.remote_data_tick()
    seen = run_once(e)
    assert "stats | (not available) | not fetched yet" in seen["listing"]
    assert state(e)["state"] == "running"
    go.touch()
    finish(e)


def test_without_sources_nothing_starts(cfg, monkeypatch):
    monkeypatch.setattr(deploy_process, "start", no_agent)
    e = engine(cfg)
    seen = run_once(e)
    assert seen["listing"] is None and "data.md" not in seen["prompt"]
    assert not events(e) and not folder(e).parent.exists()


def test_too_big_or_unsafe_copies_are_left_out_never_mounted(cfg, monkeypatch):
    e = engine(cfg, stats=GOOD, env="echo A=1 > \"$KOI_DATA_DIR/.env\"")
    finish(e)
    finish(e, "env")
    cfg.runner.mount_copy_max_mb = 0
    monkeypatch.setattr("koi.mount_copy._cp", lambda *a: False)  # no copy-on-write here
    seen = run_once(e)
    assert "stats | (not available) | too big to copy (0 MB > 0 MB cap)\n" in seen["listing"]
    assert "env | (not available) | refused: contains .env" in seen["listing"]
    assert seen["spec"].mounts == [] and "copy" not in seen
    assert len(events(e, "mount_error")) >= 2


def test_links_do_not_lead_out_and_a_mount_of_the_same_name_moves(cfg, tmp_path):
    (tmp_path / "stats").mkdir()
    (tmp_path / "stats" / "mine").write_text("mine")
    cfg.runner.mounts = [str(tmp_path / "stats")]
    e = engine(cfg, stats=f"ln -s {tmp_path}/stats/mine \"$KOI_DATA_DIR/out\"; {GOOD}")
    finish(e)
    listing = run_once(e)["listing"]
    assert "/data/stats-2 | snapshot |" in listing
    assert "changes are lost; a copy without 1 link(s) that lead outside it" in listing
