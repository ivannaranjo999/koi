"""T-383: koi's terminal output is plain ASCII tables and Key: value blocks, like docker or kubectl.

Every read-only command runs against a seeded project; none may print an icon, emoji, arrow, middle dot,
ellipsis or typographic dash, nor leave trailing spaces. Ticket titles and agent text are user data, so the
seed uses plain words only.
"""
import builtins
import json
import re
import sys
import types

import pytest

from koi import cli, config as config_mod, doctor, projects, remote_data, remote_data_config, textfmt, usage
from koi.board import Board
from koi.store import Store

SAMPLE = """You are currently using your subscription to power your Claude Code usage

Current session: 63% used \u00b7 resets Dec 8, 3:10pm (Europe/Madrid)
Current week (all models): 75% used \u00b7 resets Dec 8, 7pm (Europe/Madrid)
"""


@pytest.fixture
def proj(repo, monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    monkeypatch.setattr(builtins, "input", lambda p="": pytest.fail("prompted"))
    monkeypatch.setattr(usage, "fetch_raw", lambda *a, **k: SAMPLE)
    monkeypatch.setattr(doctor, "run_checks", lambda c: [
        doctor.Check("repo", True, str(c.repo)),
        doctor.Check("dashboard", False, "not configured (optional)", "set dashboard_port", required=False),
        doctor.Check("docker", False, "not reachable", "start docker")])
    pdir = projects.init_project(repo, "demo")
    monkeypatch.chdir(repo)
    cfg = config_mod.load(pdir.name)
    b = Board.for_config(cfg)
    b.create("Plan the thing", "", status="backlog", priority=2)
    b.create("Build the thing", "", status="review", priority=1, kind="bug")
    b.create("Old work", "", status="done", priority=3)
    t = b.create("Asks a human", "", status="needs_human")
    b.update(t.id, human_actions=[{"id": "A1", "what": "Flip a switch", "why": "it is off", "status": "open"}])
    st = Store(cfg.db_path)
    work = tmp_path / "run1"
    (work / "out").mkdir(parents=True)
    (work / "out" / "stream.jsonl").write_text("\n".join(json.dumps(e) for e in [
        {"type": "system", "subtype": "init", "session_id": "s1", "model": "sonnet"},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "Looking at the code"},
                                                      {"type": "tool_use", "name": "Bash", "input": {"command": "ls"}}]}},
        {"type": "user", "message": {"content": [{"type": "tool_result", "is_error": True, "content": "x" * 300}]}},
        {"type": "result", "subtype": "success", "num_turns": 3, "total_cost_usd": 0.1, "result": "done"}]))
    rid = st.add_run("T-002", "programmer", "sonnet", model_reason="default routing: too few samples")
    st.update_run(rid, cost_usd=0.4, status="finished", outcome="success", input_tokens=1000, output_tokens=200,
                  cache_read_tokens=5000, num_turns=3, workdir=str(work))
    st.decision("model", "sonnet", "learned: sonnet 80% best", ticket_id="T-002")
    st.decision("release", "wait", "nothing to release")
    st.event("merged", "T-003 merged into koi/dev", "T-003")
    sources = remote_data_config.parse({"stats": {"run": "true"}})
    load = config_mod.load
    monkeypatch.setattr(config_mod, "load", lambda *a, **k: (c := load(*a, **k), setattr(c, "remote_data", sources))[0])
    failure = {"result": "exit code 3", "output": "no such host \u2026", "finished": "2026-12-23T10:00:00+00:00"}
    remote_data.save(st, "stats", {"state": "failed", "open": True, "started": failure["finished"], "failure": failure,
                                   "fetched": "2026-12-20T10:00:00+00:00", **failure})
    return cfg


COMMANDS = [
    [], ["status"], ["status", "-a"], ["get", "tickets"], ["get", "tickets", "-a"], ["get", "tickets", "--queue"],
    ["get", "T-002"], ["describe", "T-002"], ["get", "T-004"], ["get", "release"], ["describe", "T-002"], ["describe", "T-004"], ["describe", "usage"], ["describe", "-h"], ["logs", "1"], ["logs", "T-002"],
    ["get", "cost"], ["get", "cost", "-a"], ["get", "cost", "--overhead"], ["get", "models"], ["get", "models", "-a"], ["get", "usage"], ["get", "usage", "--full"],
    ["get", "digest"], ["doctor"], ["get", "jobs"], ["describe", "job", "selfcheck"], ["describe", "job", "data-stats"], ["describe", "todo", "DATA", "F-stats"], ["get", "skills"], ["get", "mcp"],
    ["describe", "mcp"], ["get", "projects"], ["get", "todo"], ["get", "todo", "-v"], ["get", "config"],
    ["get", "roles"], ["get", "runs"], ["logs", "--events"], ["describe", "project"], ["get", "workflow"], ["get", "devices"], ["-h"], ["get", "tickets", "-h"], ["describe", "config", "git.push"], ["describe", "role", "reviewer"], ["describe", "skill", "frontend-design"], ["get", "config", "-h"], ["chat"], ["chat", "-h"],
]


@pytest.mark.parametrize("argv", COMMANDS, ids=lambda a: " ".join(a) or "koi")
def test_output_is_plain_ascii_without_trailing_spaces(proj, argv, capsys):
    try:
        cli.main(["-p", "demo", "--no-input", *argv])
    except SystemExit:
        pass
    cap = capsys.readouterr()
    for name, text in (("stdout", cap.out), ("stderr", cap.err)):
        bad = sorted({c for c in text if c in textfmt.BANNED})
        assert not bad, f"koi {' '.join(argv)}: {name} prints {bad}:\n{text}"
    trailing = [ln for ln in cap.out.splitlines() if ln != ln.rstrip()]
    assert not trailing, f"koi {' '.join(argv)}: trailing spaces in {trailing[:3]}"
    assert cap.out.strip() or cap.err.strip(), f"koi {' '.join(argv)} printed nothing"


def test_table_layout():
    out = textfmt.table(["id", "cost", "title"], [("T-1", "$1.00", "short"), ("T-22", "$10.50", "a " * 40)],
                        flex=2, max_width=40)
    lines = out.splitlines()
    assert lines[0] == "ID      COST  TITLE"
    assert lines[1].startswith("T-1    $1.00  short") and lines[2].startswith("T-22  $10.50  a a")
    assert all(len(ln) <= 40 and ln == ln.rstrip() for ln in lines) and lines[2].endswith("...")


def test_kv_when_and_human():
    assert textfmt.kv([("Name", "koi"), ("Skipped", None), ("Warnings", ["one", "two"])]) == \
        "Name:     koi\nWarnings: one\n          two"
    assert textfmt.when(None) == "-" and textfmt.when("2026-12-21T12:00:00+00:00").startswith("2026-12-21 ")
    assert textfmt.human(1234567) == "1.2M" and textfmt.human(3264644, "B") == "3.3MB" and textfmt.human(12) == "12"
    assert textfmt.plain("a \u2192 b \u2026 c \u2014 d") == "a -> b ... c - d"


LONG = [("T-1001", "codes and checks of a long note " * 4, "1,234,567", "koi set config billing.pace " * 3, "a title " * 20),
        ("T-22", "short", "$10.50", "waits for T-461, T-4620 and T-46300 " * 3, "Ends with T-12345 " * 9)]


@pytest.mark.parametrize("limit", [80, 120])
@pytest.mark.parametrize("opts", [{}, {"flex": 4}, {"flex": 4, "shrink": [1]}, {"flex": 4, "wrap": [3]},
                                  {"flex": 4, "shrink": [1], "wrap": [3]}, {"shrink": [1, 3, 4]}])
def test_table_is_never_wider_than_the_limit(limit, opts):
    out = textfmt.table(["id", "note", "cost", "why", "title"], LONG, max_width=limit, **opts)
    assert all(len(ln) <= limit and ln == ln.rstrip() for ln in out.splitlines()), out
    known = {i for r in LONG for c in r for i in re.findall(r"T-\d+", c)}
    assert set(re.findall(r"T-\d*", out)) <= known and {"T-1001", "T-22"} <= set(re.findall(r"T-\d+", out))
    assert "1,234,567" in out and "$10.50" in out
    if 3 in opts.get("wrap", []):
        assert out.count("T-46300") == 3 and "waits for" in out  # wrapped, so nothing is lost


def test_table_breaks_a_long_word_only_as_the_last_resort():
    rows = [("billing.some_very_long_setting_name", "x" * 60, "T-461 built-in default")]
    out = textfmt.table(["key", "value", "origin"], rows, max_width=80, shrink=[1])
    assert rows[0][0] in out and "xxx..." in out and max(map(len, out.splitlines())) <= 80
    out = textfmt.table(["key", "value", "origin"], rows, max_width=40)
    assert "T-461" in out and max(map(len, out.splitlines())) <= 40
    assert "".join(ln[:14].strip() for ln in out.splitlines()[1:]).startswith("billing.some")


def test_table_that_fits_is_unchanged_by_shrink_and_wrap():
    rows = [("T-1", "one", "two"), ("T-22", "three", "four")]
    assert textfmt.table(["id", "a", "b"], rows, max_width=80, shrink=[1], wrap=[2]) == \
        textfmt.table(["id", "a", "b"], rows, max_width=80) == "ID    A      B\nT-1   one    two\nT-22  three  four"


@pytest.mark.parametrize("tty, encoding, term, ok", [
    (True, "utf-8", "xterm", True), (True, "UTF8", "xterm", True), (False, "utf-8", "xterm", False),
    (True, "ascii", "xterm", False), (True, "latin-1", "xterm", False), (True, "utf-8", "dumb", False),
    (True, None, "xterm", False), (True, "nonsense", "xterm", False)])
def test_symbols_only_on_a_utf8_terminal(monkeypatch, tty, encoding, term, ok):
    monkeypatch.setattr(sys, "stdout", types.SimpleNamespace(isatty=lambda: tty, encoding=encoding))
    monkeypatch.setenv("TERM", term)
    result = textfmt.symbols()
    monkeypatch.undo()
    assert result is ok
