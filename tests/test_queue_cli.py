"""koi queue, queue.load/render_text and GET /api/queue (T-331)."""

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
        {"code": "role_limit", "icon": "👥", "entries": [
            {"id": "T-5", "reasons": [{"code": "role_limit", "text": "2 programmers already run", "clears_when": "one finishes"}]}]},
        {"code": "zz_future", "icon": "•", "entries": [
            {"id": "T-6", "reasons": [{"code": "zz_future", "text": "waits for the moon", "clears_when": "the moon rises"}]}]},
    ],
    "unexplained": [], "release": [],
}


def test_render_text_parts_and_unknown_code():
    out = queue.render_text(SNAP)
    lines = out.splitlines()
    assert lines[0] == "Agents: 2 of 3, all 3 agent slots are busy, when T-1 finishes"
    assert lines[1] == "Stages: backlog 3, building 2"
    for part in ("RUNNING", "NEXT", "WAITING"):
        assert part in lines
    assert any(ln.split()[:3] == ["T-1", "programmer", "sonnet"] for ln in lines) and "no AI" in out
    assert any(ln.split()[:2] == ["1", "T-4"] and ln.endswith("bug, priority 1") for ln in lines)
    assert "Role limit reached" in out
    assert "waits for the moon" in out and "the moon rises" in out


def test_render_merge_queue():
    line = [{"pos": 1, "id": "T-1", "title": "A", "stage": "checking", "text": "runs", "blocked_by": []},
            {"pos": 2, "id": "T-2", "title": "B", "stage": "waiting_check", "text": "no slot: T-10", "blocked_by": ["T-1"]}]
    lines = queue.render_text({**SNAP, "merge_queue": line}).splitlines()
    at = lines.index("MERGE QUEUE")
    assert lines.index("RUNNING") < at < lines.index("NEXT")
    assert lines[at + 1].split() == ["#", "ID", "STAGE", "WAITS", "FOR"]
    assert lines[at + 2].split() == ["1", "T-1", "checking", "runs"]
    assert lines[at + 3].endswith("waiting check  T-1; no slot: T-10")
    assert "MERGE QUEUE\nnone" in queue.render_text({**SNAP, "merge_queue": []})
    assert "MERGE QUEUE" not in queue.render_text(SNAP)  # written by an older koi


def test_load_missing_and_broken(tmp_path):
    st = Store(tmp_path / "k.db")
    assert queue.load(st) is None
    st.set("queue", "{not json")
    assert queue.load(st) is None
    st.set("queue", "[1]")
    assert queue.load(st) is None
    assert queue.render_text({})  # an empty snapshot still renders


def test_cli_queue(web, home, capsys):
    assert cli.main(["-p", "webby", "queue"]) == 0
    assert "No queue yet" in capsys.readouterr().out
    Store(load_project("webby").db_path).set("queue", json.dumps(SNAP))
    assert cli.main(["-p", "webby", "queue"]) == 0
    assert "waits for the moon" in capsys.readouterr().out
    assert cli.main(["-p", "webby", "queue", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == SNAP


def test_api_and_json_carry_the_same_merge_queue(web, home, capsys):
    line = [{"pos": 1, "id": "T-1", "title": "A", "stage": "checking", "text": "runs", "blocked_by": []}]
    Store(load_project("webby").db_path).set("queue", json.dumps({**SNAP, "merge_queue": line}))
    assert cli.main(["-p", "webby", "queue", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["merge_queue"] == line
    assert json.loads(call(f"{web}/api/queue?project=webby")[1])["queue"]["merge_queue"] == line


def test_api_queue(web):
    assert json.loads(call(f"{web}/api/queue?project=webby")[1]) == {"queue": None}
    Store(load_project("webby").db_path).set("queue", json.dumps(SNAP))
    assert json.loads(call(f"{web}/api/queue?project=webby")[1]) == {"queue": SNAP}
    assert json.loads(call(f"{web}/api/queue")[1]) == {"queue": SNAP}  # the only project
