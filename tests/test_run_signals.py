"""What a run did so far (koi.run_signals): changed files, test history, turns and context, from recorded streams."""

import json
import sqlite3
from pathlib import Path

import pytest

from koi import feed, run_signals
from koi.store import Store
from koi.web import assets

from engine_helpers import happy_agent, make_engine

STREAMS = Path(__file__).parent / "fixtures" / "streams"
EMPTY = {"files": [], "tests": [], "budget": {"turns": None, "max_turns": None, "context": None},
         "texts": {"files": "", "tests": "", "turns": "", "context": ""}}


def read(tmp_path, *events, running=True, cap=None):
    p = tmp_path / "stream.jsonl"
    p.write_text("\n".join(e if isinstance(e, str) else json.dumps(e) for e in events))
    return run_signals.signals(feed.read(p, running), cap)


def use(key, name, args, **usage):
    return {"type": "assistant", "message": {"id": f"m{key}", "usage": usage,
                                             "content": [{"type": "tool_use", "id": key, "name": name, "input": args}]}}


def answer(key, text="ok", error=False, extra=None):
    return {"type": "user", "tool_use_result": extra,
            "message": {"content": [{"type": "tool_result", "tool_use_id": key, "content": text, "is_error": error}]}}


def edit(key, path, old="a", new="b"):
    return [use(key, "Edit", {"file_path": path, "old_string": old, "new_string": new}), answer(key)]


def ran(*outputs):
    return [e for n, out in enumerate(outputs) for e in
            (use(f"t{n}", "Bash", {"command": "pytest -q"}), answer(f"t{n}", *(out if isinstance(out, tuple) else (out,))))]


def test_claude_stream():
    got = run_signals.signals(feed.read(STREAMS / "claude.jsonl", False), 60)
    assert got["files"] == [{"path": "src/koi/engine.py", "added": 2, "removed": 1, "size": "+2 -1",
                             "label": "last changes of src/koi/engine.py",
                             "preview": ["-b = 2", "+b = 3", "+c = 4"]}]  # not gone.py (failed), not out/handoff.md
    assert got["tests"] == [{"failed": 2, "passed": 812}, {"failed": 0, "passed": 814}]
    assert got["budget"] == {"turns": 12, "max_turns": 60, "context": 1000}
    assert got["texts"] == {"files": "1 file changed, +2 -1", "tests": "failing 2 -> 0", "turns": "12 of 60 turns",
                            "context": "1k context"}


@pytest.mark.parametrize("tool, files, text", [
    ("codex", [("src/b.py", None, []), ("src/a.py", None, [])], "2 files changed"),
    ("copilot", [("src/a.py", 2, ["-a = 1", "+a = 2", "+b = 3"])], "1 file changed, +2 -1"),
    ("gemini", [("src/a.py", 2, ["-a = 1", "+a = 2", "+b = 3"])], "1 file changed, +2 -1")])
def test_other_tools_leave_out_what_they_do_not_say(tool, files, text):
    got = run_signals.signals(feed.read(STREAMS / f"{tool}.jsonl", False), 60)
    assert [(f["path"], f["added"], f["preview"]) for f in got["files"]] == files
    assert got["tests"] == [{"failed": 1, "passed": 3}]
    assert (got["budget"]["turns"], got["budget"]["context"]) == (None, None)
    assert got["texts"] == {"files": text, "tests": "failing 1", "turns": "", "context": ""}


def test_nothing_to_read_gives_empty_signals(tmp_path):
    assert read(tmp_path) == read(tmp_path, '{"type": "assis') == EMPTY
    assert run_signals.signals(feed.read(tmp_path / "none.jsonl")) == EMPTY


def test_files_are_one_row_each_with_the_newest_change_first(tmp_path):
    got = read(tmp_path, *edit("1", "/work/repo/a.py"), *edit("2", "/home/x/runs/00007-T-1-builder/repo/b.py"),
               *edit("3", "./a.py", "x\ny", "x"), *edit("4", "/work/ctx/ticket.md"), *edit("5", "../out/result.json"),
               *edit("6", "/work/repo/out/kept.py"),
               use("7", "Bash", {"command": "sed -i s/a/b/ c.py"}), answer("7"), '{"half')
    assert [(f["path"], f["size"]) for f in got["files"]] == [("out/kept.py", "+1 -1"), ("a.py", "+1 -2"), ("b.py", "+1 -1")]
    assert got["files"][1]["preview"] == ["-a", "+b", "-y"]
    assert got["texts"]["files"] == "3 files changed, +3 -4"


@pytest.mark.parametrize("running", [True, False])
def test_calls_without_an_answer_do_not_count(tmp_path, running):
    got = read(tmp_path, edit("1", "a.py")[0], use("2", "Bash", {"command": "pytest"}), running=running)
    assert (got["files"], got["tests"]) == ([], [])


def test_the_patch_of_the_answer_wins_and_previews_are_capped(tmp_path):
    lines = [" same", "-old", *(f"+{n}" for n in range(60)), "+" + "x" * 5000, "\\ No newline at end of file"]
    got = read(tmp_path, use("1", "Write", {"file_path": "a.py", "content": "1"}),
               answer("1", extra={"structuredPatch": [{"lines": lines}]}))["files"][0]
    assert (got["added"], got["removed"], len(got["preview"])) == (61, 1, run_signals.PREVIEW)
    assert got["preview"][-2] == "+59" and len(got["preview"][-1]) < 300


@pytest.mark.parametrize("outputs, facts, text", [
    (("3 failed, 9 passed", "1 failed, 1 error, 10 passed", "1 failed, 1 error, 10 passed", "12 passed"),
     [(3, 9), (2, 10), (0, 12)], "failing 3 -> 2 -> 0"),
    (("12 passed", "14 passed"), [(0, 12), (0, 14)], "14 tests passed"),
    ((("Exit code 2\nboom", True), "4 passed"), [(None, None), (0, 4)], "failing ? -> 0"),
    ((("Exit code 2\nboom", True),), [(None, None)], "tests failing"),
    (("ok  \texample.com/pkg\t0.1s",), [(0, None)], "tests passed"),
    (("Command running in background with ID: 1",), [], ""),
    (("=== 3 skipped in 0.01s ===", "1 skipped", "0 passed, 0 failed"), [], ""),
    (("2 failed, 1 passed", "3 skipped", "3 passed, 1 skipped"), [(2, 1), (0, 3)], "failing 2 -> 0"),
    (("test result: ok. 3 passed; 0 failed\n   Doc-tests shop\ntest result: ok. 0 passed; 0 failed",), [(0, 3)],
     "3 tests passed"),
    ((("Exit code 1\n3 skipped", True),), [(None, None)], "tests failing"),
    (tuple(f"{n} failed" for n in range(9, 0, -1)), [(n, 0) for n in range(8, 0, -1)],
     "failing 8 -> 7 -> 6 -> 5 -> 4 -> 3 -> 2 -> 1")])
def test_test_history(tmp_path, outputs, facts, text):
    got = read(tmp_path, *ran(*outputs))
    assert [(t["failed"], t["passed"]) for t in got["tests"]] == facts
    assert got["texts"]["tests"] == text


def test_turns_and_context_so_far(tmp_path):
    first, second = use("1", "Read", {}, input_tokens=5), use("2", "Read", {}, input_tokens=4, cache_read_input_tokens=84000)
    helper = {**use("3", "Read", {}, input_tokens=9), "parent_tool_use_id": "2"}
    got = read(tmp_path, first, second, second, use("2", "Read", {}), helper)
    assert got["budget"] == {"turns": 2, "max_turns": None, "context": 84004} and got["texts"]["turns"] == "2 turns"
    assert got["texts"]["context"] == "84k context"


def test_an_older_database_gets_the_column(tmp_path):
    path = tmp_path / "koi.db"
    rid = Store(path).add_run("T-1", "builder", "opus")
    with sqlite3.connect(path) as db:
        db.execute("ALTER TABLE runs DROP COLUMN max_turns")
    assert Store(path).run(rid)["max_turns"] is None


def test_the_engine_saves_the_turn_cap(cfg):
    e = make_engine(cfg, happy_agent)
    t = e.board.create("A", "text", status="planned", role="programmer")
    rid = e.start_run(t, "programmer")
    cap = e.store.run(rid)["max_turns"]
    assert cap and f"{cap} turns" in e.store.events_of_kind("run_started")[0]["message"]


def test_the_page_gets_the_signals_and_draws_them_as_text(repo):
    from koi import config, projects
    from koi.web import api_activity

    projects.init_project(repo, "demo")
    cfg = config.load("demo")
    store = Store(cfg.db_path)
    rid = store.add_run("T-1", "builder", "opus")
    out = cfg.runs_dir / f"{rid:05d}-T-1-builder" / "out"
    out.mkdir(parents=True)
    bad = "<img onerror=alert(1)>"
    out.joinpath("stream.jsonl").write_text("\n".join(json.dumps(e) for e in edit("1", f"/work/repo/{bad}", "a", bad)))
    store.update_run(rid, workdir=str(out.parent), max_turns=60)
    got = api_activity.run_feed("demo", rid)["signals"]
    assert (got["files"][0]["path"], got["files"][0]["preview"]) == (bad, ["-a", f"+{bad}"])
    assert got["files"][0]["label"] == f"last changes of {bad}"
    assert got["texts"]["turns"] == "1 of 60 turns"
    script = (assets.JS_DIR / "runfeed.js").read_text()
    assert "innerHTML" not in script and "insertAdjacentHTML" not in script and "files changed" not in script
    assert "last changes of" not in script  # run_signals words it, the view only draws it
