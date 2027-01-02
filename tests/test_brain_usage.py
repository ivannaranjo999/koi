"""What runs read from the brain and from code: the stream parser, the two 7-day windows and `koi get cost`."""

import datetime as dt
import json
import sqlite3

from koi import brain_runs, brain_usage, stream_calls, streamfile
from koi.board import Board
from koi.store import Store
from koi.views import cost as cost_view


def call(i, name, args, parent=None):
    return {"type": "assistant", "parent_tool_use_id": parent,
            "message": {"content": [{"type": "tool_use", "id": i, "name": name, "input": args}]}}


def answer(i, content, error=False):
    return {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": i, "content": content,
                                                      "is_error": error}]}}


def stream(workdir, events):
    (workdir / "out").mkdir(parents=True, exist_ok=True)
    path = workdir / "out" / "stream.jsonl"
    path.write_text("\n".join(json.dumps(e) for e in events) + "\nnot json\n")
    return path


def steps(*pairs):
    """(tool, input, result) -> events; every result is the text."""
    out = []
    for n, (name, args, content) in enumerate(pairs):
        out += [call(f"t{n}", name, args), answer(f"t{n}", content)]
    return out


def test_counts_brain_reads_code_reads_and_leaves_out_screenshots(tmp_path):
    image = [{"type": "image", "source": {"data": "A" * 4000}}]
    path = stream(tmp_path, steps(
        ("Read", {"file_path": "/work/ctx/brain/Brief.md"}, "b" * 400),
        ("Read", {"file_path": "/work/ctx/brain-staged/Map.md"}, [{"type": "text", "text": "s" * 40}]),
        ("Read", {"file_path": "/work/repo/src/a.py"}, "c" * 800),
        ("Read", {"file_path": "src/b.py"}, "c" * 40),
        ("Grep", {"pattern": "x"}, "g" * 80),
        ("Bash", {"command": "sed -n 1,9p src/a.py | head -3"}, "c" * 120),
        ("Bash", {"command": "grep -rn foo src/ tests/ | tail"}, "c" * 160),
        ("Read", {"file_path": "/work/out/shots/a.png"}, image),
        ("Read", {"file_path": "/work/repo/logo.png"}, image),
        ("Read", {"file_path": "/work/ctx/ticket.md"}, "t" * 4000),
        ("Bash", {"command": "pytest -q"}, "p" * 4000),
    ) + [call("sub", "Read", {"file_path": "/work/repo/c.py"}, parent="agent1"), answer("sub", "c" * 40),
         call("bad", "Read", {"file_path": "/work/ctx/brain/Gone.md"}), answer("bad", "no file", error=True)])

    got = brain_usage.parse(path, tmp_path)

    assert got.brain_tokens == 110
    assert got.code_tokens == 200 + 10 + 20 + 30 + 40 + 10
    assert got.notes == ["Brief.md", "Map.md"]


def test_shell_reads_follow_cd_globs_and_share_a_mixed_result(tmp_path):
    (tmp_path / "ctx" / "brain").mkdir(parents=True)
    for name in ("Brief.md", "Map.md", "Map - CLI.md"):
        (tmp_path / "ctx" / "brain" / name).write_text("x")
    path = stream(tmp_path, steps(
        ("Bash", {"command": "cd /work/ctx; cat ticket.md brain/Brief.md"}, "x" * 800),
        ("Bash", {"command": "cat 'brain/Map*.md'"}, "x" * 40),  # the shell stayed in ctx/
    ))

    got = brain_usage.parse(path, tmp_path)

    assert (got.brain_tokens, got.code_tokens) == (100 + 10, 0)
    assert got.notes == ["Brief.md", "Map - CLI.md", "Map.md"]


def test_local_runner_paths(tmp_path):
    (tmp_path / "ctx").mkdir()
    (tmp_path / "ctx" / "run.sh").write_text(f"cd {tmp_path}/repo || exit 97\n")
    path = stream(tmp_path, steps(
        ("Bash", {"command": "cat a.py"}, "c" * 40),
        ("Read", {"file_path": f"{tmp_path}/ctx/brain/Brief.md"}, "b" * 80)))

    got = brain_usage.parse(path, tmp_path)

    assert (got.brain_tokens, got.code_tokens) == (20, 10)


def test_only_claude_runs_are_recorded_and_an_error_is_an_event(tmp_path, monkeypatch):
    store = Store(tmp_path / "koi.db")
    stream(tmp_path, steps(("Read", {"file_path": "a.py"}, "c" * 40)))
    run = {"id": store.add_run("T-1", "builder", "sonnet"), "tool": "codex", "ticket_id": "T-1"}
    brain_runs.ended(store, run, tmp_path)
    assert store.brain_runs_since("") == []
    brain_runs.ended(store, {**run, "tool": "claude"}, tmp_path)
    assert [r["code_tokens"] for r in store.brain_runs_since("")] == [10]

    def broken(*a):
        raise ValueError("boom")

    monkeypatch.setattr(brain_usage, "parse", broken)
    brain_runs.ended(store, {**run, "tool": "claude"}, tmp_path)
    assert store.events_of_kind("brain_usage_error")


NOW = dt.datetime(2027, 1, 20, tzinfo=dt.timezone.utc)


def record(store, role, days_ago, brain, code, notes, now=NOW):
    rid = store.add_run("T-1", role, "sonnet")
    store.update_run(rid, status="finished",
                     started_at=(now - dt.timedelta(days=days_ago)).isoformat(timespec="seconds"))
    store.add_brain_run(rid, brain, code, notes)


def test_two_windows_and_a_role_without_data(tmp_path):
    store = Store(tmp_path / "koi.db")
    record(store, "builder", 1, 4000, 20000, ["A.md", "B.md"])
    record(store, "builder", 6, 2000, 10000, ["A.md"])
    record(store, "builder", 10, 8000, 30000, [])
    record(store, "reviewer", 2, 100, 200, ["A.md"])
    record(store, "uiux", 15, 1, 1, [])  # older than both windows
    store.add_run("T-1", "architect", "opus")  # nothing recorded

    got = brain_usage.report(store, NOW)

    assert [r["role"] for r in got] == ["builder", "reviewer"]
    assert got[0]["recent"] == {"runs": 2, "brain_tokens": 3000, "code_tokens": 15000, "notes_opened": 1.5}
    assert got[0]["previous"]["code_tokens"] == 30000 and got[1]["previous"] is None
    assert brain_usage.rows(got)[-1] == ("reviewer", "7 before", 0, "-", "-", "-")


def test_cost_shows_the_section_whatever_the_period_and_only_with_data(cfg):
    store, board = Store(cfg.db_path), Board(cfg.board_dir)
    empty = cost_view.data(cfg, store, board, "today")
    assert empty["brain_usage"] == [] and "CODE TOKENS" not in cost_view.render(empty)
    record(store, "builder", 10, 4000, 23000, ["A.md"], now=dt.datetime.now(dt.timezone.utc))

    text = cost_view.render(cost_view.data(cfg, store, board, "today"))

    assert "ESTIMATED" in text and "CODE TOKENS" in text
    assert "23.0k" in text or "23k" in text


def test_a_database_from_before_the_table_gets_it(cfg):
    cfg.db_path.parent.mkdir(parents=True, exist_ok=True)
    Store(cfg.db_path).db.close()
    old = sqlite3.connect(cfg.db_path)
    old.execute("DROP TABLE brain_run")
    old.commit()
    old.close()

    assert brain_usage.report(Store(cfg.db_path)) == []


def test_reads_a_packed_transcript_and_a_raw_line_separator(tmp_path):
    path = stream(tmp_path, [call("r", "Read", {"file_path": "/work/repo/a.py"})])
    with path.open("a") as f:  # claude writes U+2028 unescaped inside a JSON string
        f.write(json.dumps(answer("r", "c" * 39 + "\u2028"), ensure_ascii=False) + "\n")
    assert streamfile.pack(path)

    assert brain_usage.parse(path, tmp_path).code_tokens == 10
    assert brain_usage.parse(tmp_path / "no" / "stream.jsonl", tmp_path) is None


def test_result_text_has_no_image_blocks():
    image = {"type": "image", "source": {"data": "x" * 400}}
    assert stream_calls.result_text([{"type": "text", "text": "ab"}, image, "c"]) == "abc"
    assert stream_calls.result_text(None) == "" and stream_calls.result_text("abc") == "abc"
