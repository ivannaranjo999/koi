"""A usage/budget pause (`paused_until`) stops only AI stages; a human pause stops everything."""

import datetime as dt

from koi import workflow as w
from test_engine import FixedBudget, happy_agent, make_engine  # noqa: F401
from test_executor_command import ExplodingBudget, ShellRunner, engine_with_stage, run_ticks


def usage_pause(e):
    e.store.set("paused_until", (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1)).isoformat())


def test_usage_pause_still_starts_command_stage(cfg):
    e, t = engine_with_stage(cfg, "true")
    usage_pause(e)
    assert e.is_paused() and e.usage_paused()
    run_ticks(e)
    assert e.board.get(t.id).status == "after"


def test_usage_pause_blocks_ai_stage(cfg):
    e = make_engine(cfg, happy_agent)
    usage_pause(e)
    e.board.create("AI work")
    e.tick()
    assert not e.runner.started
    assert e.candidates() == []


def test_usage_pause_candidates_keep_only_commands(cfg):
    e, t = engine_with_stage(cfg, "true")
    e.board.create("AI work")  # backlog: planner
    usage_pause(e)
    assert [(c.id, r) for c, r in e.candidates()] == [(t.id, "command")]


def test_human_pause_blocks_command_stage(cfg):
    e, t = engine_with_stage(cfg, "true")
    e.store.set("paused", "1")
    e.tick()
    assert not e.runner.started
    assert not e.usage_paused()


def test_expired_usage_pause_is_cleared(cfg):
    e = make_engine(cfg, happy_agent)
    e.store.set("paused_until", (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=1)).isoformat())
    assert not e.is_paused()
    assert e.store.get("paused_until") in (None, "")


def test_usage_pause_does_not_block_merge(cfg):
    from test_engine import run_until_quiet
    e = make_engine(cfg, happy_agent)
    t = e.board.create("Add feature")
    run_until_quiet(e)
    assert e.board.get(t.id).status == "ready_to_merge"
    usage_pause(e)
    assert e.merge(e.board.get(t.id))
    assert e.board.get(t.id).status == "done"
