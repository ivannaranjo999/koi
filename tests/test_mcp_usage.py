"""MCP usage parsing and storage (T-372)."""

import json

from koi import mcp_probe
from koi.mcp_usage import estimate_tokens, parse_calls, split_name
from koi.store import Store
from test_mcp_probe import run, stdio


def use(i, name):
    return {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": i, "name": name, "input": {}}]}}


def res(i, text, err=False):
    return {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": i, "content": text,
                                                     "is_error": err}]}}


def write(path, events):
    path.write_text("\n".join(e if isinstance(e, str) else json.dumps(e) for e in events) + "\n")


def test_parse_counts_errors_and_ignores_other_tools(tmp_path):
    p = tmp_path / "s.jsonl"
    write(p, [use("a", "mcp__docs__search"), res("a", "x" * 40), "not json{", use("b", "mcp__docs__search"),
              res("b", [{"type": "text", "text": "boom"}], True), use("c", "Read"), res("c", "file")])
    got = parse_calls(p)
    assert list(got) == [("docs", "search")]
    c = got[("docs", "search")]
    assert (c.calls, c.errors, c.result_tokens, c.duration_ms) == (2, 1, 11, None)


def test_tool_name_with_double_underscore_and_duration(tmp_path):
    assert split_name("mcp__docs__a__b") == ("docs", "a__b") and split_name("Read") is None
    p = tmp_path / "s.jsonl"
    u, r = use("a", "mcp__s__t__x"), res("a", "hi")
    u["timestamp"], r["timestamp"] = "2026-01-01T00:00:00Z", "2026-01-01T00:00:02Z"
    write(p, [u, r])
    assert parse_calls(p)[("s", "t__x")].duration_ms == 2000
    assert parse_calls(tmp_path / "missing") == {} and estimate_tokens("abcde") == 2


def test_store_roundtrip_and_old_db(tmp_path):
    s = Store(tmp_path / "k.db")
    rid = s.add_run("T-1", "programmer", "m")
    s.add_mcp_run(rid, "T-1", "planned", "docs", 120)
    s.set_mcp_turns(rid, 7)
    s.add_mcp_calls(rid, [("docs", "search", 2, 1, 11, None)])
    got = s.mcp_for_run(rid)
    assert got["servers"][0]["turns"] == 7 and got["calls"][0]["calls"] == 2
    assert s.mcp_runs_since("2000-01-01")[0]["schema_tokens"] == 120
    assert s.mcp_calls_since("2000-01-01")[0]["stage"] == "planned"
    Store(tmp_path / "k.db")  # reopening keeps working


def test_old_db_gets_mcp_tables(tmp_path):
    path = tmp_path / "old.db"
    s = Store(path)
    rid = s.add_run("T-1", "programmer", "m")
    s.db.execute("DROP TABLE mcp_run"); s.db.execute("DROP TABLE mcp_calls"); s.db.commit(); s.db.close()
    s2 = Store(path)
    s2.add_mcp_run(rid, "T-1", "planned", "docs", 5)
    assert s2.mcp_for_run(rid)["servers"][0]["schema_tokens"] == 5


def test_probe_sets_schema_tokens_and_old_entries_load():
    r = run(stdio())
    assert r.schema_tokens > 0
    d = r.to_dict(); d.pop("schema_tokens")
    assert mcp_probe.ProbeResult.from_dict(d).schema_tokens == 0
