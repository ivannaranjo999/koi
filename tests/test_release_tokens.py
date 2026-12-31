"""Automatic release while every open ticket only waits for usage (T-151)."""

import datetime as dt
import json

import pytest

from conftest import git
from engine_helpers import FixedBudget, make_engine, run_until_quiet, settle
from test_release import _auto_setup, changelog_agent


@pytest.fixture
def held(cfg, tmp_path, monkeypatch):
    """(remote, engine, parent id): one merged part of a split idea; its other part keeps it from being released."""
    remote = _auto_setup(cfg, tmp_path, monkeypatch)
    e = make_engine(cfg, changelog_agent)
    parent = e.board.create("Big idea", status="split").id
    sibling = e.board.create("Other part", parent=parent, status="needs_human")
    e.board.create("Ship it", parent=parent)
    run_until_quiet(e)
    assert git("tag", "--list", cwd=remote) == ""
    e.release_model_fn = lambda p, m: pytest.fail("no tokens: the model must not be asked")
    e.budget = FixedBudget(0, dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=3))  # out of tokens
    e.board.update(sibling.id, status="planned", role="programmer")
    return remote, e, parent


def _tick(e, n=3):
    for _ in range(n):
        e.tick()
        settle(e)


def _reason(e):
    return json.loads(e.store.get("release_last_decision"))["reason"]


def test_releases_when_every_open_ticket_waits_for_usage(held):
    remote, e, _ = held
    e.board.create("New idea")
    started = len(e.runner.started)
    _tick(e)
    assert e.usage_paused() and len(e.runner.started) == started
    assert git("tag", "--list", cwd=remote) == "v0.1.0"
    released = [ev["message"] for ev in e.store.events(200) if ev["kind"] == "release_check"]
    assert "release: idle: every open ticket only waits for usage" in released


@pytest.mark.parametrize("other", ["needs_human", "depends_on", "ready_to_merge", "human_pause"])
def test_any_other_wait_is_not_idle(held, other):
    remote, e, _ = held
    if other == "depends_on":
        first = e.board.create("First")
        e.board.create("Second", depends_on=[first.id])
    elif other == "human_pause":
        e.store.set("paused", "1")
    else:
        e.board.create("Waits", status=other)
    _tick(e)
    assert git("tag", "--list", cwd=remote) == ""
    assert "still has open tickets" in _reason(e)


def test_waiting_for_the_budget_of_another_tool_counts_too(held):
    _, e, _ = held
    t = e.board.create("On codex")
    _tick(e, 2)  # in the tick that starts the pause a ticket may still show its older reason
    assert e._only_waits_for_tokens()
    others = [r for r in e.reasons.all() if t.id not in r.tickets]
    e.reasons.clear()
    for r in others:
        e.reasons.add(r.code, r.text, r.tickets, r.blocks, r.clears_when, r.stage, r.data)
    assert not e._only_waits_for_tokens()  # no reason: it may start next
    e._hold("tool_gate", "codex: usage limit reached", t.id)
    assert e._only_waits_for_tokens()
    e._hold("usage_slow", "the budget allows 1 of 3 agents now", t.id)
    assert not e._only_waits_for_tokens()  # agents still run


def test_no_open_ticket_is_the_plain_idle_rule(cfg):
    assert not make_engine(cfg, changelog_agent)._only_waits_for_tokens()
