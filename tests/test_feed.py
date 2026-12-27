"""The readable feed of a run (koi.feed): plain sentences, groups, errors and the phase, from recorded streams."""

import datetime as dt
import json
from pathlib import Path

import pytest

from koi import cli, config as config_mod, feed, feed_shell, feed_words, projects, transcript
from koi.store import Store
from koi.web import assets

STREAMS = Path(__file__).parent / "fixtures" / "streams"
LINES = (STREAMS / "claude.jsonl").read_text().splitlines()


def write(tmp_path, *events) -> Path:
    p = tmp_path / "stream.jsonl"
    p.write_text("\n".join(e if isinstance(e, str) else json.dumps(e) for e in events))
    return p


def rows(path, running=True):
    return [i.row() for i in feed.read(path, running).items]


def test_claude_stream_reads_as_sentences():
    got = [(r["kind"], r["text"]) for r in rows(STREAMS / "claude.jsonl", False)]
    assert got == [
        ("say", "I start with the ticket."),
        ("act", "Read ticket.md and project-summary.md"),
        ("act", "Read 3 files"),
        ("act", "Searched for _check_conflicts"),
        ("act", "Searched for no_such_name: nothing found"),
        ("say", "The check compares the wrong branch. I fix it in the engine and add a test."),
        ("act", "Edited engine.py (+2 -1)"),
        ("act", "Ran the tests: 812 passed, 2 failed"),
        ("act", "Tried to edit gone.py"),
        ("act", "Ran the tests: 814 passed"),
        ("act", "Committed: T-012: compare with the base branch"),
        ("say", "All tests pass. I write the handoff."),
        ("act", "Edited handoff.md (+2 -0)"),
        ("end", "Finished after 12 turns, $0.42")]


def test_errors_say_why_in_one_line_and_keep_the_raw_command():
    bad = [r for r in rows(STREAMS / "claude.jsonl") if r["error"]]
    assert [r["why"] for r in bad] == ["tests/test_engine.py::test_conflicts - AssertionError: assert 1 == 2",
                                       "File does not exist."]
    assert "pytest -q tests/test_engine.py" in bad[0]["details"][0] and "2 failed" in bad[0]["details"][1]
    three = next(r for r in rows(STREAMS / "claude.jsonl") if r["text"] == "Read 3 files")
    assert len(three["details"]) == 3


def test_codex_stream():
    got = rows(STREAMS / "codex.jsonl")
    assert [r["text"] for r in got] == ["I look at the tests first.", "Read test_a.py", "Edited a.py and b.py",
                                        "Ran the tests: 3 passed, 1 failed", "Stopped"]
    assert got[1]["details"] == ["cat tests/test_a.py"]
    assert (got[-1]["error"], got[-1]["why"]) == (True, "usage limit reached")


def test_copilot_stream():
    got = rows(STREAMS / "copilot.jsonl")
    assert [r["text"] for r in got] == [
        "Thinking: I check the tests.", "I look at the tests first.", "Read test_a.py", "Edited a.py (+2 -1)",
        "Started a helper agent: Find the callers", "Ran the tests: 3 passed, 1 failed", "Read gone.py",
        "Copilot reported an error", "Stopped"]
    assert [r["why"] for r in got if r["error"]] == ["1 failed, 3 passed", "File not found", "usage limit reached", "exit code 1"]
    assert feed.read(STREAMS / "copilot.jsonl").tokens == 40


def test_odd_copilot_events_do_not_raise(tmp_path):
    odd = [{"type": "assistant.message"}, {"type": "assistant.message", "data": 3}, {"type": "tool.execution_start"},
           {"type": "tool.execution_start", "data": {"toolCallId": "1", "toolName": "view", "arguments": "x"}},
           {"type": "tool.execution_complete", "data": {"toolCallId": "nope", "result": 4}},
           {"type": "tool.new", "data": {}}, {"type": "session.error"}, {"type": "result", "sessionId": "s", "exitCode": 0}]
    got = rows(write(tmp_path, *odd))
    assert got[-1]["text"] == "Finished" and got[-2]["why"] == "no reason given"


def test_gemini_stream():
    got = rows(STREAMS / "gemini.jsonl")
    assert [r["text"] for r in got] == [
        "I look at the tests first.", "Read test_a.py", "Edited a.py (+2 -1)", "Looked at the web: example.com",
        "Ran the tests: 3 passed, 1 failed", "Read gone.py", "One test fails.", "Gemini reported an error", "Stopped"]
    assert [r["why"] for r in got if r["error"]] == [
        "1 failed, 3 passed", "File not found", "Quota exceeded", "You exceeded your current quota"]
    assert feed.read(STREAMS / "gemini.jsonl").tokens == 1050


def test_gemini_message_grows_while_it_is_streamed(tmp_path):
    lines = (STREAMS / "gemini.jsonl").read_text().splitlines()
    first, both = (rows(write(tmp_path, *lines[:n])) for n in (3, 4))
    assert [r["text"] for r in first] == ["I look at the"] and [r["text"] for r in both] == ["I look at the tests first."]
    assert first[0]["id"] == both[0]["id"]


def test_odd_gemini_events_do_not_raise(tmp_path):
    odd = [{"type": "init"}, {"type": "message"}, {"type": "message", "role": "assistant", "content": 3, "delta": True},
           {"type": "message", "role": "assistant", "content": " ", "delta": True}, {"type": "tool_use"},
           {"type": "message", "role": "assistant", "content": "a", "delta": True}, {"type": "error", "severity": "warning"},
           {"type": "tool_use", "tool_name": "web_fetch", "tool_id": 1, "parameters": "x"}, {"type": "new.event"},
           {"type": "tool_result", "tool_id": "nope", "output": 4}, {"type": "result", "status": "success", "stats": 3}]
    got = rows(write(tmp_path, *odd))
    assert [r["text"] for r in got if r["kind"] != "act"] == ["a", "Gemini reported a warning", "Finished"]


@pytest.mark.parametrize("last_words, phase", [
    ("ticket.md", "Reading the ticket"), ("no_such_name", "Exploring the code"), ("b = 3", "Editing"),
    ("tests/test_engine.py 2>&1", "Running tests"), ("2 failed", "Fixing failures"), ("gone.py", "Fixing failures"),
    ("814 passed", "Running tests"), ("git commit", "Committing"), ("handoff.md", "Writing the handoff")])
def test_phase_follows_the_latest_actions(tmp_path, last_words, phase):
    upto = next(i for i, line in enumerate(LINES) if last_words in line)
    assert feed.read(write(tmp_path, *LINES[:upto + 1])).phase == phase


def test_unanswered_call_runs_now_but_not_in_a_run_that_ended(tmp_path):
    call = {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "1", "name": "Bash",
                                                          "input": {"command": "pytest -q"}}]}}
    path = write(tmp_path, call, '{"type": "assis')  # the last line is half written
    assert [(r["text"], r["pending"]) for r in rows(path)] == [("Running the tests", True)]
    assert [(r["text"], r["pending"]) for r in rows(path, False)] == [("Ran the tests", False)]


def test_odd_events_and_a_missing_file_do_not_raise(tmp_path):
    odd = [None, 7, [], {}, {"type": "assistant"}, {"type": "assistant", "message": {"content": "x", "usage": 3}},
           {"type": "user", "message": {"content": [None, {"type": "tool_result", "tool_use_id": "nope"}]}},
           {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": None, "input": []}]}},
           {"type": "item.completed", "item": None}, {"type": "item.completed", "item": {"id": 1, "type": "file_change"}},
           {"type": "error", "message": "boom"}]
    assert rows(write(tmp_path, *odd))[-1]["why"] == "boom"
    empty = feed.read(tmp_path / "none.jsonl")
    assert (empty.phase, feed.render(empty, 7)) == ("Starting", "Nothing to show yet.")


def test_steps_of_a_helper_agent_stay_behind_its_own_line(tmp_path):
    def use(key, name, args, parent=None):
        return {"type": "assistant", "parent_tool_use_id": parent,
                "message": {"id": key, "content": [{"type": "tool_use", "id": key, "name": name, "input": args}]}}
    path = write(tmp_path, use("1", "Agent", {"description": "Find the callers"}), use("2", "Read", {"file_path": "a"}, "1"))
    assert [r["text"] for r in rows(path)] == ["Started a helper agent: Find the callers"]


@pytest.mark.parametrize("command, kind, targets", [
    ("cd src && cat a.py b.py | head -5", "read", ["src/a.py", "src/b.py"]),
    ("PYTHONPATH=src timeout 60 python3 -m pytest -q x.py | tail", "test", []),
    ("npm run test", "test", []), ("uv run pytest", "test", []),
    ("git add . && git commit -m 'a; b | c'", "commit", []),
    ("rg -n 'a|b' src", "search", ["a|b"]),
    ("wc -c a.txt && jq -c .x b.json && head -n 5 c.py", "read", ["a.txt", "b.json", "c.py"]),
    ("cat > new.txt <<'EOF'\npytest\nEOF", "edit", ["new.txt"]),
    ("sed -i 's/a/b/' x.py", "edit", ["x.py"]),
    ("koi-shot http://x out.png", "shot", []), ("pip install -e .", "install", []),
    ("echo 'unclosed", "other", ["echo"]), ("", "other", ["a command"])])
def test_shell_commands(command, kind, targets):
    got = feed_shell.describe(command)
    assert (got.kind, got.targets) == (kind, targets)


@pytest.mark.parametrize("command, text", [
    ("python3 - <<'E'\nprint(1)\nE", "Ran a Python script"), ("make x; node y.js", "Ran make and node"),
    ("a1; b1; c1; d1", "Ran a1, b1 and 2 more")])
def test_other_programs_are_named(command, text):
    action = feed_words.start("Bash", {"command": command})
    assert feed_words.sentence(action) == text


def test_elapsed_and_cost_so_far():
    now = dt.datetime(2026, 12, 24, 13, 5, tzinfo=dt.timezone.utc)
    for started, text in (("2026-12-24T13:04:20+00:00", "40 s"), ("2026-12-24T12:53:00+00:00", "12 min"),
                          ("2026-12-24T12:00:00+00:00", "1 h 05 min"), (None, "-")):
        assert feed.elapsed(started, None, now) == text


@pytest.fixture
def run(repo, monkeypatch):
    projects.init_project(repo, "demo")
    cfg = config_mod.load("demo")
    store = Store(cfg.db_path)
    rid = store.add_run("T-12", "builder", "opus", effort="high")
    out = cfg.runs_dir / f"{rid:05d}-T-12-builder" / "out"
    out.mkdir(parents=True)
    (out / "stream.jsonl").write_text("\n".join(LINES[:-1]) + "\n")
    store.update_run(rid, workdir=str(out.parent))
    return rid, store, out


def test_koi_logs_prints_the_feed_and_raw_the_old_output(run, capsys):
    rid, store, _ = run
    assert cli.main(["-p", "demo", "logs", str(rid)]) == 0
    text = capsys.readouterr().out
    for part in ("Writing the handoff", "T-12", "builder", "opus, high effort", "known when it ends", "Read 3 files",
                 "  ! Ran the tests: 812 passed, 2 failed - tests/test_engine.py"):
        assert part in text
    assert "toolu_" not in text and "file_path" not in text
    assert cli.main(["-p", "demo", "logs", "T-12", "--raw"]) == 0
    assert "tool    Read {\"file_path\"" in capsys.readouterr().out


def test_dashboard_feed(run):
    from koi.web import server

    rid, store, out = run
    got = server.run_feed("demo", rid)
    assert got["running"] and got["phase"] == "Writing the handoff" and got["note"] == ""
    assert dict(got["facts"])["Ticket"] == "T-12"
    store.update_run(rid, status="finished", cost_usd=0.42)
    done = server.run_feed("demo", rid)
    assert (done["phase"], dict(done["facts"])["Cost"], done["running"]) == ("Finished", "$0.42", False)
    store.update_run(rid, workdir=str(out.parent.parent.parent))
    for bad in (rid, 999):
        with pytest.raises(server.ApiError):
            server.run_feed("demo", bad)


def test_dashboard_feed_keeps_the_newest_lines(run, monkeypatch):
    from koi.web import api_activity

    monkeypatch.setattr(api_activity, "FEED_ITEMS", 2)
    got = api_activity.run_feed("demo", run[0])
    assert [i["text"] for i in got["items"]][-1] == "Edited handoff.md (+2 -0)"
    assert got["note"] == f"11 earlier lines are not shown here; koi logs {run[0]} prints all."


def test_the_note_is_the_same_text_for_the_page_and_the_terminal(run):
    from koi.web import api_activity

    rid, _, out = run
    assert feed.note(feed.read(out / "stream.jsonl"), rid, 1).startswith("1 earlier line is not shown here;")
    (out / "stream.jsonl").unlink()
    got = api_activity.run_feed("demo", rid)
    assert got["items"] == [] and got["note"] == feed.render(feed.Feed(), rid) == "Nothing to show yet."
    script = (assets.JS_DIR / "runfeed.js").read_text()
    assert "note.textContent = d.note;" in script and "earlier line" not in script and "Nothing to show" not in script


THOUGHT = "**Where is the bug?**\n\nThe check compares the wrong branch. " + "It should use the base branch. " * 10 + "So I edit the engine."


def thinking(*blocks):
    return {"type": "assistant", "message": {"id": "t", "content": list(blocks)}}


def test_thinking_is_one_short_line_with_the_whole_thought_in_its_details(tmp_path):
    path = write(tmp_path, thinking({"type": "thinking", "thinking": THOUGHT, "signature": "s"}),
                 thinking({"type": "thinking", "thinking": "Short one."}, {"type": "text", "text": "I edit it."}))
    long, short, say = rows(path)
    assert (long["kind"], long["details"]) == ("think", [THOUGHT])
    assert long["text"].startswith("Thinking: **Where is the bug?** The check") and long["text"].endswith("...")
    assert "\n" not in long["text"] and len(long["text"]) <= len("Thinking: ") + feed.THINK_MAX
    assert (short["text"], short["details"], say["kind"]) == ("Thinking: Short one.", [], "say")


def test_thoughts_without_text_show_nothing_and_do_not_split_a_group(tmp_path):
    def look(key):
        return {"type": "tool_use", "id": key, "name": "Read", "input": {"file_path": f"{key}.py"}}
    path = write(tmp_path, thinking(look("a")), thinking({"type": "thinking", "thinking": "", "signature": "s"}),
                 thinking({"type": "redacted_thinking", "data": "x"}, {"type": "thinking", "thinking": None}), thinking(look("b")))
    assert [r["text"] for r in rows(path, False)] == ["Read a.py and b.py"]
    assert "think" not in transcript.render(path)


def test_codex_reasoning_is_a_thought(tmp_path):
    item = {"id": "i1", "type": "reasoning", "text": "I check the tests."}
    path = write(tmp_path, {"type": "item.started", "item": item}, {"type": "item.completed", "item": item})
    assert [(r["kind"], r["text"]) for r in rows(path)] == [("think", "Thinking: I check the tests.")]


def test_koi_logs_shortens_thoughts_and_full_prints_them(run, capsys):
    rid, _, out = run
    long = THOUGHT + " word" * 1200 + " the very end"  # longer than any cut
    with (out / "stream.jsonl").open("a") as f:
        f.write(json.dumps(thinking({"type": "thinking", "thinking": long})) + "\n")

    def logs(*flags):
        assert cli.main(["-p", "demo", "logs", str(rid), *flags]) == 0
        return capsys.readouterr().out
    assert "  Thinking: **Where is the bug?**" in logs() and "the very end" not in logs()
    assert "  Thinking:\n    **Where is the bug?**\n\n    The check" in logs("--full") and "the very end" in logs("--full")
    assert "think   **Where is the bug?** The check" in logs("--raw") and "the very end" not in logs("--raw")
    assert "the very end" in logs("--raw", "--full")
    assert "think   " not in transcript.render(out / "stream.jsonl", thoughts=False)


def test_the_page_reads_thoughts_as_markdown_and_keeps_them_closed():
    script = (assets.JS_DIR / "runfeed.js").read_text()
    assert "think ? mdInline(i.text)" in script and "think ? mdView(i.details[0])" in script
    assert 'el("details",{}, el("summary"' in script  # no `open`


def refused_call(key, name, args, text, event=True):
    """What Claude writes when it refuses a call: the call, an event of its own (newer versions), the failed answer."""
    return [{"type": "assistant", "message": {"content": [{"type": "tool_use", "id": key, "name": name, "input": args}]}},
            *([{"type": "system", "subtype": "permission_denied", "tool_name": name, "tool_use_id": key, "message": text}] if event else []),
            {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": key, "content": text, "is_error": True}]}}]


NEEDS_OK = "This command requires approval"
REFUSED = [
    ("Bash", {"command": "ruby x.rb"}, NEEDS_OK, False, "Tried to run ruby"),
    ("Bash", {"command": "ruby x.rb", "description": "Print the first column"}, NEEDS_OK, False, "Print the first column"),
    ("Bash", {"command": "X=1 pytest -q"}, NEEDS_OK, True, "Tried to run the tests"),
    ("Bash", {"command": "git commit -m x"}, "This Bash command contains multiple operations. The following part requires approval: git commit -m x",
     False, "Tried to commit"),
    ("Bash", {"command": "echo $(cat a)", "description": "Show a"}, "A nested command in this command can't be checked before it runs", True, "Show a"),
    ("Edit", {"file_path": "/work/repo/a.py", "old_string": "a", "new_string": "b"},
     "Claude requested permissions to write to /work/repo/a.py, but you haven't granted it yet.", False, "Tried to edit a.py"),
    ("Read", {"file_path": "/etc/x"}, "Claude requested permissions to read from /etc/x, but you haven't granted it yet.", False, "Tried to read x"),
    ("WebFetch", {"url": "https://a.example/b"}, "Claude requested permissions to use WebFetch, but you haven't granted it yet.", True,
     "Tried to look at the web: a.example"),
]


@pytest.mark.parametrize("name, args, answer, event, line", REFUSED)
def test_a_refused_call_does_not_read_as_if_koi_waited(tmp_path, name, args, answer, event, line):
    path = write(tmp_path, *refused_call("a", name, args, answer, event))
    shown = feed.read(path, role="reviewer")
    [row] = [i.row() for i in shown.items]
    assert (row["text"], row["why"]) == (line, "Not allowed for the reviewer; it goes on another way")
    assert row["error"] and not row["pending"]
    for word in ("approval", "granted", "can't be checked"):
        assert word not in json.dumps(row) and word not in feed.render(shown, 1)
    assert shown.actions[0].refused and shown.actions[0].tested is None  # a refused test run is no test result


def test_a_command_that_failed_is_not_a_refused_one(tmp_path):
    path = write(tmp_path, *refused_call("a", "Bash", {"command": "cat a"}, "cat: a: Permission denied", event=False))
    shown = feed.read(path, role="reviewer")
    assert not shown.actions[0].refused and shown.items[0].row()["why"] == "cat: a: Permission denied"


def test_the_live_view_and_koi_logs_name_the_role_of_a_refused_call(run, capsys):
    from koi.web import server

    _, store, out = run
    rid = store.add_run("T-12", "reviewer", "opus")
    (out / "stream.jsonl").write_text("\n".join(map(json.dumps, refused_call("a", "Bash", {"command": "ruby x.rb"}, NEEDS_OK))))
    store.update_run(rid, workdir=str(out.parent))
    [row] = server.run_feed("demo", rid)["items"]
    assert row["why"] == "Not allowed for the reviewer; it goes on another way"
    assert cli.main(["-p", "demo", "logs", str(rid)]) == 0
    assert "Tried to run ruby - Not allowed for the reviewer; it goes on another way" in " ".join(capsys.readouterr().out.split())
