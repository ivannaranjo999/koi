"""`koi get cost` periods: `all` is the default and named first, numbers follow the period, local midnight."""

import datetime as dt
import time

import pytest

from koi import budget, cli, config as config_mod, ops_cost, projects
from koi.board import Board
from koi.store import Store
from koi.views import cost as cost_view

UTC = dt.timezone.utc


def run(store, ticket, cost, started_at, role="programmer"):
    rid = store.add_run(ticket, role, "sonnet")
    store.update_run(rid, cost_usd=cost, status="finished", started_at=started_at.isoformat())


def done_ticket(board, title):
    return board.create(title, status="done").id


@pytest.fixture
def proj(repo, monkeypatch):
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    pdir = projects.init_project(repo, "demo")
    monkeypatch.chdir(repo)
    return config_mod.load(pdir.name)


@pytest.fixture
def berlin():
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("TZ", "Europe/Berlin")
        time.tzset()
        yield
    time.tzset()


def test_default_period_is_all_and_the_first_line_names_it(proj, capsys):
    store = Store(proj.db_path)
    run(store, "T-1", 1.0, dt.datetime(2020, 3, 5, 12, tzinfo=UTC))
    run(store, "T-1", 2.0, dt.datetime.now(UTC))
    assert cli.main(["get", "cost"]) == 0
    out = capsys.readouterr().out
    assert out.splitlines()[0] == "Period: all, since 2020-03-05"
    assert "$3.00" in out
    assert cli.main(["get", "cost", "--overhead"]) == 0
    assert capsys.readouterr().out.splitlines()[0] == "Period: all, since 2020-03-05"


def test_period_line_without_runs(proj, capsys):
    assert cli.main(["get", "cost"]) == 0
    assert capsys.readouterr().out.splitlines()[0] == "Period: all, no runs yet"


def test_per_ticket_follows_the_period(cfg):
    store, board = Store(cfg.db_path), Board(cfg.board_dir)
    old, new = done_ticket(board, "old"), done_ticket(board, "new")
    long_ago = dt.datetime(2020, 3, 5, tzinfo=UTC)
    now = dt.datetime.now(UTC)
    run(store, old, 10.0, long_ago)
    run(store, new, 6.0, long_ago)
    run(store, new, 2.0, now)
    every = cost_view.data(cfg, store, board, "all")
    assert (every["avg_done"], every["done"]) == (9.0, 2)
    month = cost_view.data(cfg, store, board, "month")
    assert (month["avg_done"], month["done"]) == (2.0, 1)


def test_day_and_month_start_at_local_midnight_across_dst(berlin):
    winter = dt.datetime(2027, 1, 15, 12, tzinfo=UTC)
    assert ops_cost.period_start("today", winter) == dt.datetime(2027, 1, 14, 23, tzinfo=UTC)
    assert ops_cost.period_start("month", winter) == dt.datetime(2026, 12, 31, 23, tzinfo=UTC)
    assert ops_cost.period_line("month", "2026-12-31T23:00:00+00:00") == "Period: month, since 2027-01-01"
    # 28 March 2027 has 23 hours, and April starts in summer time
    march = dt.datetime(2027, 3, 28, 12, tzinfo=UTC)
    assert ops_cost.day_start(march) == dt.datetime(2027, 3, 27, 23, tzinfo=UTC)
    assert ops_cost.day_start(march, 1) == dt.datetime(2027, 3, 28, 22, tzinfo=UTC)
    assert ops_cost.month_start(march, 1) == dt.datetime(2027, 3, 31, 22, tzinfo=UTC)


def test_caps_use_the_local_day_and_month(cfg, berlin):
    store = Store(cfg.db_path)
    now = dt.datetime(2027, 1, 1, 0, 30, tzinfo=UTC)  # 01:30 local, New Year
    run(store, "T-1", 5.0, dt.datetime(2026, 12, 31, 22, 30, tzinfo=UTC))  # last year, local
    run(store, "T-1", 2.0, dt.datetime(2026, 12, 31, 23, 30, tzinfo=UTC))  # today, local
    api = budget.ApiBudget(cfg, store, clock=lambda: now)
    assert api.spent() == (2.0, 2.0)
    cfg.billing.per_day_usd = 1.0
    assert api.gate().resume_at == dt.datetime(2027, 1, 1, 23, tzinfo=UTC)
    cfg.billing.per_month_usd = 1.0
    assert api.gate().resume_at == dt.datetime(2027, 1, 31, 23, tzinfo=UTC)
    cfg.tool_limits = {"codex": {"runs_per_day": 1}}
    rid = store.add_run("T-2", "programmer", "m")
    store.update_run(rid, tool="codex", started_at="2026-12-31T23:10:00+00:00")
    assert budget.tool_gate(cfg, store, "codex", clock=lambda: now).resume_at is not None


def test_describe_cost_is_gone(proj, capsys):
    with pytest.raises(SystemExit) as e:
        cli.main(["describe", "cost"])
    assert e.value.code == 2
