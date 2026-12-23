"""Shared by the codex end-to-end tests: real runner, real `run.sh`, the fake CLI of `fixtures/fake_codex`."""

import json
import time
from pathlib import Path

from koi.engine import Engine
from koi.store import Store

from engine_helpers import FixedBudget

FAKE_DIR = Path(__file__).resolve().parent / "fixtures" / "fake_codex"


def codex_engine(cfg, runner, budget=None):
    store = Store(cfg.db_path)
    return Engine(cfg, runner=runner, budget=budget or FixedBudget(),
                  notifier=lambda *a, **k: store.event("notice", a[0]), store=store)


def planned(engine, **meta):
    t = engine.board.create("Job", status="planned", role="programmer")
    engine.board.update(t.id, complexity="small", **meta)
    return t


def run_stage(engine, ticket_id, timeout=30.0):
    """Tick until a run is started, then poll that run (only) until it ends; returns its row."""
    before = len(engine.store.runs(ticket_id))
    engine.tick()
    runs = engine.store.runs(ticket_id)
    assert len(runs) == before + 1, [e["message"] for e in engine.store.events(20)]
    end = time.monotonic() + timeout
    while engine.store.runs(ticket_id)[0]["status"] == "running":
        assert time.monotonic() < end, "the codex run did not end in time"
        time.sleep(0.05)
        engine.check_runs()
    return engine.store.runs(ticket_id)[0]


def seen_by_codex(run):
    """What the fake CLI recorded about its own invocation."""
    return json.loads((Path(run["workdir"]) / "out" / "fake-codex.json").read_text())


def assert_codex_run(run):
    """The fake's stream was parsed into the run row, at no cost."""
    assert (run["tool"], run["status"], run["outcome"]) == ("codex", "finished", "success")
    assert (run["input_tokens"], run["cache_read_tokens"], run["output_tokens"]) == (120, 30, 45)
    assert (run["num_turns"], run["cost_usd"], run["session_id"]) == (1, 0, "fake-thread")
