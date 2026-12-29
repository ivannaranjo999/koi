"""`koi mcp usage` parser wiring and the MCP lines of `koi get cost` (T-373)."""

import pytest

from koi.views import cost as cost_view
from koi import cli, ops
from koi.board import Board
from koi.store import Store


def parse(*argv):
    return cli._build_parser().parse_args(["mcp", *argv])


def test_usage_defaults_to_week_without_json():
    a = parse("usage")
    assert (a.action, a.names, a.period, a.json) == ("usage", [], "week", False)


def test_usage_name_period_and_json():
    a = parse("usage", "docs", "--period", "month", "--json")
    assert (a.action, a.names, a.period, a.json) == ("usage", ["docs"], "month", True)
    assert parse("usage", "--period", "today").period == "today"


def test_usage_rejects_an_unknown_period(capsys):
    with pytest.raises(SystemExit):
        parse("usage", "--period", "year")


def test_usage_dispatches_to_cmd_usage(monkeypatch):
    from koi import mcp_cli, mcp_usage_cli
    seen = []
    monkeypatch.setattr(mcp_usage_cli, "cmd_usage", lambda a: seen.append(a) or 0)
    assert mcp_cli.run(parse("usage", "docs")) == 0
    assert seen and seen[0].names == ["docs"]


def _seed_mcp(store, rid):
    store.add_mcp_run(rid, "T-1", "build", "docs", 100)
    store.set_mcp_turns(rid, 2)
    store.add_mcp_calls(rid, [("docs", "search", 3, 1, 60, None)])


def test_cost_text_has_mcp_lines_only_with_mcp_rows(cfg):
    store, board = Store(cfg.db_path), Board(cfg.board_dir)
    rid = store.add_run("T-1", "build", "sonnet")
    store.update_run(rid, cost_usd=1.0, status="finished", input_tokens=1000)
    before = cost_view.render(cost_view.data(cfg, store, board, "month"))
    assert "MCP" not in before
    _seed_mcp(store, rid)
    after = cost_view.render(cost_view.data(cfg, store, board, "month"))
    assert after.startswith(before.rstrip("\n"))  # the rest of koi get cost is unchanged
    extra = after[len(before.rstrip("\n")):].strip().splitlines()
    assert extra[0].startswith("MCP, ESTIMATED: 3 CALLS, 1 ERRORS")
    assert "T-1" in extra[-1]
