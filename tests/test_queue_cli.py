"""koi get tickets --queue, queue.load/render_text and GET /api/queue (T-331)."""

import json

from koi import cli, queue
from koi.store import Store
from koi.web.server import load_project

from test_supervisor_web import call, home, web  # noqa: F401  (fixtures)

SNAP = {
    "ts": "2026-12-19T10:00:00",
    "now": {"agents_used": 2, "agents_max": 3, "limit": {"code": "no_slot", "text": "all 3 agent slots are busy"},
            "changes_at": "when T-1 finishes"},
    "stages": [{"status": "backlog", "count": 3, "gates": []},
               {"status": "building", "count": 2, "gates": [{"code": "docker_gate", "icon": "🐳"}]}],
    "running": [{"id": "T-1", "role": "programmer", "model": "sonnet", "since": "09:50"},
                {"id": "check:T-2", "role": "check", "model": "no AI", "since": "09:55"}],
    "next": [{"id": "T-4", "rank": 1, "tags": ["bug", "priority 1"]}],
    "waiting": [
        {"code": "no_slot", "icon": "👥", "entries": [
            {"id": "T-5", "reasons": [{"code": "no_slot", "text": "2 programmers already run", "clears_when": "one finishes"}]}]},
        {"code": "zz_future", "icon": "•", "entries": [
            {"id": "T-6", "reasons": [{"code": "zz_future", "text": "waits for the moon", "clears_when": "the moon rises"}]}]},
    ],
    "unexplained": [], "release": [],
}


def test_render_text_parts_and_unknown_code():
    out = queue.render_text(SNAP)
    lines = out.splitlines()
    assert lines[0] == "2 of 3 agents  waits: agents busy, when T-1 finishes"
    assert any(ln.split()[:4] == ["RUNNING", "T-1", "programmer", "sonnet"] for ln in lines) and "no AI" in out
    assert any(ln.split() == ["NEXT", "1", "T-4"] for ln in lines)
    assert "agents busy" in out and "2 programmers" not in out
    assert "waits for the moon" in out and "the moon rises" in out


def test_render_merge_queue():
    line = [{"pos": 1, "id": "T-1", "title": "A", "stage": "merging", "text": "runs", "blocked_by": []},
            {"pos": 2, "id": "T-2", "title": "B", "stage": "waiting_merge", "text": "one lane: T-1 merging", "blocked_by": ["T-1"]}]
    out = queue.render_text({**SNAP, "merge_queue": line})
    assert "MERGING  T-1 > merging, then T-2" in out.splitlines()
    assert out.index("RUNNING") < out.index("MERGING") < out.index("NEXT")
    assert "MERGING" not in queue.render_text({**SNAP, "merge_queue": []})
    assert "MERGING" not in queue.render_text(SNAP)  # written by an older koi


def test_load_missing_and_broken(tmp_path):
    st = Store(tmp_path / "k.db")
    assert queue.load(st) is None
    st.set("queue", "{not json")
    assert queue.load(st) is None
    st.set("queue", "[1]")
    assert queue.load(st) is None
    assert queue.render_text({})  # an empty snapshot still renders


def test_cli_queue(web, home, capsys):
    assert cli.main(["-p", "webby", "get", "tickets", "--queue"]) == 0
    assert "No queue yet" in capsys.readouterr().out
    Store(load_project("webby").db_path).set("queue", json.dumps(SNAP))
    assert cli.main(["-p", "webby", "get", "tickets", "--queue"]) == 0
    assert "waits for the moon" in capsys.readouterr().out
    assert cli.main(["-p", "webby", "get", "tickets", "--queue", "-o", "json"]) == 0
    assert json.loads(capsys.readouterr().out) == SNAP


def test_api_and_json_carry_the_same_merge_queue(web, home, capsys):
    line = [{"pos": 1, "id": "T-1", "title": "A", "stage": "merging", "text": "runs", "blocked_by": []}]
    Store(load_project("webby").db_path).set("queue", json.dumps({**SNAP, "merge_queue": line}))
    assert cli.main(["-p", "webby", "get", "tickets", "--queue", "-o", "json"]) == 0
    assert json.loads(capsys.readouterr().out)["merge_queue"] == line
    assert json.loads(call(f"{web}/api/queue?project=webby")[1])["queue"]["merge_queue"] == line


def test_api_queue(web):
    assert json.loads(call(f"{web}/api/queue?project=webby")[1]) == {"queue": None}
    Store(load_project("webby").db_path).set("queue", json.dumps(SNAP))
    assert json.loads(call(f"{web}/api/queue?project=webby")[1]) == {"queue": {**SNAP, "now": {**SNAP["now"], "agents": "2 of 3 agents"}}}
    assert json.loads(call(f"{web}/api/queue")[1]) == json.loads(call(f"{web}/api/queue?project=webby")[1])  # the only project
