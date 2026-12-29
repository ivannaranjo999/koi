"""Stop or restart one running agent from the view of its run (T-525)."""

import datetime as dt
import json
import os
import shutil
import subprocess

import pytest

from koi import ops, projects, run_control
from koi.board import Board
from koi.runners import RunState
from koi.store import Store
from koi.supervisor import requests_dir, state_path
from koi.supervisor_parts.state_file import submit_request
from koi.web import assets

from conftest import git, settle, write_result
from engine_helpers import _planned, happy_agent
from test_conflicts import _replace, _scenario, resolving_agent
from test_person_stop import engine, working
from test_supervisor_web import call, home, make_repo, supervisor, web  # noqa: F401  (home and web are fixtures)
from test_web_lan import HOST, pair, req, srv  # noqa: F401  (srv is a fixture)


def _run(e, tid):
    return e.store.runs(tid, limit=1)[0]


# ------------------------------------------------------------------ the engine side
def test_restart_starts_the_same_stage_again_with_the_work_kept(cfg):
    seen = []

    def script(role, spec):
        seen.append(sorted(p.name for p in (spec.workdir / "repo").glob("wip*.py")))
        working(role, spec)

    e = engine(cfg, script)
    t = _planned(e)
    e.tick()
    first = _run(e, t.id)
    said = run_control.restart(e, first["id"])
    assert "its work is kept. The builder starts again when a slot is free." in said
    e.tick()
    second, old, t = _run(e, t.id), e.store.run(first["id"]), e.board.get(t.id)
    assert (old["status"], old["outcome"]) == ("interrupted", "stopped")
    assert second["id"] != first["id"] and (second["role"], second["status"]) == ("builder", "running")
    assert (t.status, t.meta["attempts"], t.meta["bounces"]) == ("in_progress", 0, 0)
    assert seen == [[], [f"wip{first['id']}.py"]]
    assert len(e.store.events_of_kind("run_restarted")) == 1
    with pytest.raises(ValueError, match="already ended"):  # a second click, or an old page
        run_control.restart(e, first["id"])
    assert e.runner.stopped == [first["handle"]] and _run(e, t.id)["status"] == "running"


def test_a_run_that_just_ended_keeps_its_result(cfg):
    e = engine(cfg, happy_agent)
    t = _planned(e)
    e.tick()
    run = _run(e, t.id)
    e.runner.ended.add(run["handle"])
    assert "just ended by itself" in run_control.restart(e, run["id"])
    assert e.runner.stopped == [] and not e.store.events_of_kind("run_restarted")
    e.tick()
    assert e.store.run(run["id"])["outcome"] == "success" and _run(e, t.id)["role"] != "builder"


@pytest.mark.parametrize("pause", [False, True])
def test_a_run_that_ends_while_it_is_stopped_keeps_its_result(cfg, pause):
    """Docker waits up to 30 seconds for an agent to end: it can finish its work in that time."""
    specs = []
    e = engine(cfg, lambda role, spec: (working(role, spec), specs.append(spec)))
    t = _planned(e)
    e.tick()
    run, stop = _run(e, t.id), e.runner.stop

    def finishes_first(handle):
        write_result(specs[0], {"status": "success", "summary": "built"})
        stop(handle)

    e.runner.stop = finishes_first
    if pause:
        ops.pause(e.store, e.board, t.id)
        e.tick()
        assert e.board.get(t.id).status == "paused"
    else:
        assert "just ended by itself" in run_control.restart(e, run["id"])
    done = e.store.run(run["id"])
    assert (done["status"], done["outcome"]) == ("finished", "success")
    assert f"wip{run['id']}.py" in git("ls-tree", "--name-only", e.board.get(t.id).meta["branch"], cwd=cfg.repo)


def test_an_agent_that_was_killed_after_it_wrote_a_result_is_restarted(cfg):
    e = engine(cfg, lambda role, spec: write_result(spec, {"status": "success"}, is_error=True))  # exit code 1
    t = _planned(e)
    e.tick()
    assert "starts again" in run_control.restart(e, _run(e, t.id)["id"])


def test_refused_while_it_starts_or_when_a_person_took_the_ticket(cfg):
    e = engine(cfg)
    t = _planned(e)
    rid = e.store.add_run(t.id, "builder", "haiku")
    with pytest.raises(ValueError, match="still starting, try again"):
        run_control.restart(e, rid)
    e.store.update_run(rid, handle="fake:1")
    ops.pause(e.store, e.board, t.id)
    with pytest.raises(ValueError, match="the ticket was paused"):
        run_control.restart(e, rid)
    e.board.update(t.id, status="planned")
    e.store.add_run(t.id, "reviewer", "haiku")  # a newer run has its place
    with pytest.raises(ValueError, match="already ended"):
        run_control.restart(e, rid)
    with pytest.raises(ValueError, match="no such run"):
        run_control.restart(e, 999)
    assert e.runner.stopped == [] and e.store.run(rid)["status"] == "running"


def test_in_a_paused_project_it_starts_after_resume(cfg):
    e = engine(cfg)
    t = _planned(e)
    e.tick()
    ops.pause(e.store, e.board)
    assert f"after Resume: {cfg.name} is paused" in run_control.restart(e, _run(e, t.id)["id"])
    e.tick()
    assert len(e.runner.started) == 1
    ops.resume(e.store, e.board)
    e.tick()
    assert len(e.runner.started) == 2


def test_a_restarted_resolver_does_not_use_up_the_budget(cfg, tmp_path):
    e, t, _ = _scenario(cfg, tmp_path, resolving_agent(), {"app.py": _replace(1, "base\n")},
                        {"app.py": _replace(1, "feature\n")})
    solve, first = e.runner.script, []
    e.runner.script = lambda role, spec: solve(role, spec) if first else first.append(role)
    ended = set()
    e.runner.stop = ended.add
    poll = e.runner.poll
    e.runner.poll = lambda h, wd: poll(h, wd) if h in ended or len(e.runner.started) > 1 else RunState(True)
    e.merge(t)
    settle(e)
    run = _run(e, t.id)
    assert run["role"] == "resolver" and e._resolver_runs(t.id)["runs"] == 1
    assert "The merge starts again" in run_control.restart(e, run["id"])
    assert e._resolver_runs(t.id)["runs"] == 0 and e.board.get(t.id).status == "ready_to_merge"
    for _ in range(6):
        e.tick()
        settle(e)
    assert e.board.get(t.id).status == "done" and e._resolver_runs(t.id)["runs"] == 1


# ------------------------------------------------------------------ the request
def test_the_supervisor_answers_the_request(home, tmp_path):  # noqa: F811
    pdir = projects.init_project(make_repo(tmp_path, "solo"), "solo")
    t = Board(pdir / "board").create("Build it", status="planned")
    sup, runners = supervisor(agent=working)
    sup.refresh_projects()
    e, ended = sup.engines["solo"], set()
    runners[0].stop = ended.add
    runners[0].poll = lambda h, wd: RunState(h not in ended)
    sup.tick()
    run = _run(e, t.id)
    submit_request("restart_run", project="solo", run=run["id"])
    sup.tick()
    submit_request("restart_run", project="solo", run=run["id"])  # asked twice
    submit_request("restart_run", project="nope", run=1)
    sup.tick()
    answers = [json.loads(p.read_text()) for p in sorted((requests_dir() / "done").glob("*.json"))]
    assert [a["ok"] for a in answers] == [True, False, False]
    assert "starts again when a slot is free" in answers[0]["message"]
    assert "already ended" in answers[1]["message"] and answers[2]["message"] == "no such project: nope"
    assert ended == {run["handle"]} and len(e.store.runs(t.id)) == 2 and _run(e, t.id)["status"] == "running"


# ------------------------------------------------------------------ the endpoints
def _koi_runs():
    state_path().parent.mkdir(parents=True, exist_ok=True)
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    state_path().write_text(json.dumps({"supervisor": {"running": True, "pid": os.getpid(), "updated": now}, "projects": {}}))


@pytest.fixture
def page(web):  # noqa: F811
    from koi import config
    cfg = config.load("webby")
    store, board = Store(cfg.db_path), Board.for_config(cfg)
    t = board.create("Job", status="in_progress")
    rid = store.add_run(t.id, "builder", "haiku")
    store.update_run(rid, handle="fake:1")

    def post(path, body=None, **k):
        status, text = call(f"{web}/api/projects/webby{path}", body or {}, **k)
        data = json.loads(text)
        return status, data.get("message") or data.get("error")
    return post, store, board, t.id, rid


def _queued():
    return [json.loads(p.read_text()) for p in requests_dir().glob("*.json")] if requests_dir().exists() else []


def test_restart_endpoint(page):
    post, store, _, tid, rid = page
    status, text = post(f"/runs/{rid}/restart")
    assert status == 400 and "`koi up -d`" in text and _queued() == []
    _koi_runs()
    assert post(f"/runs/{rid}/restart", token=None)[0] == 403
    assert post("/runs/999/restart")[0] == 404 and _queued() == []
    assert post(f"/runs/{rid}/restart") == (200, f"restarting the builder on {tid}…")
    (queued,) = _queued()
    assert queued == {"type": "restart_run", "project": "webby", "run": rid}
    store.update_run(rid, status="finished")
    assert post(f"/runs/{rid}/restart") == (400, "this run has already ended")
    assert len(_queued()) == 1


def test_stop_acts_only_on_the_run_of_the_page(page):
    post, store, board, tid, rid = page
    _koi_runs()
    old = store.add_run(tid, "planner", "haiku")
    store.update_run(old, status="finished")
    other = store.add_run(board.create("Other").id, "planner", "haiku")
    path = f"/tickets/{tid}/pause"
    assert post(path, {"run": old}) == (400, "this run has already ended")
    for wrong in (other, 999, "1", None, True, 2**70):
        assert post(path, {"run": wrong})[0] == 404
    assert board.get(tid).status == "in_progress"
    status, text = post(path, {"run": rid})
    assert status == 200 and "koi will stop its running agent; the work so far is kept" in text
    assert board.get(tid).status == "paused"
    before = board.get(tid).meta
    assert post(path, {"run": rid}) == (400, "the ticket was paused already; koi stops this run")  # a double click
    assert board.get(tid).meta == before


def test_a_phone_needs_its_login_and_the_token(srv):  # noqa: F811
    cookie = pair(srv)[1].split(";")[0]
    for path in ("/api/projects/x/runs/1/restart", "/api/projects/x/tickets/T-1/pause"):
        assert req(srv, "POST", path, HOST, {"run": 1}, cookie=cookie)[0] == 403
        assert req(srv, "POST", path, HOST, {"run": 1}, token=srv.koi_token)[0] == 401
        assert req(srv, "POST", path, "evil.example", {"run": 1}, cookie=cookie, token=srv.koi_token)[0] == 403
        assert req(srv, "POST", path, HOST, {"run": 1}, cookie=cookie, token=srv.koi_token)[0] == 404  # let in


# ------------------------------------------------------------------ the page
def test_the_buttons_ask_first_and_show_only_while_the_run_works():
    script = (assets.JS_DIR / "runcontrol.js").read_text()
    assert script.index("if (!confirm(question)) return;") < script.index("await act(")
    assert "x.disabled = true" in script and "{run:run.id}" in script and "innerHTML" not in script
    feed = (assets.JS_DIR / "runfeed.js").read_text()
    assert "runButtons(project, r)" in feed and "controls.hidden = !running;" in feed
    assert assets.JS_PARTS.index("runcontrol.js") < assets.JS_PARTS.index("runfeed.js")


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_a_cancelled_question_sends_nothing_and_a_double_click_sends_once():
    script = (assets.JS_DIR / "runcontrol.js").read_text() + """
const el = (tag, props, text)=>({...props, text, disabled:false}), asked = [], sent = [];
let yes = false, answer;
const confirm = q=>{ asked.push(q); return yes; };
const act = (path, body)=>{ sent.push([path, body]); return new Promise(r=>answer = r); };
const click = b=>b.disabled ? null : b.onclick();
(async ()=>{
  const [stop, restart] = runButtons("my app", {id:7, role:"tester", ticket:"T-3"});
  click(stop); click(restart);
  const cancelled = sent.length;
  yes = true;
  const first = click(restart); click(restart); click(stop);
  const during = sent.length;
  answer(); await first;
  click(stop);
  console.log(JSON.stringify({asked, cancelled, during, sent, labels:[stop.text, restart.text]}));
})();
"""
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr[-500:]
    got = json.loads(out.stdout)
    assert (got["cancelled"], got["during"], got["labels"]) == (0, 1, ["Stop", "Restart"])
    assert all("the tester on T-3" in q for q in got["asked"])
    assert got["sent"] == [["/api/projects/my%20app/runs/7/restart", None],
                           ["/api/projects/my%20app/tickets/T-3/pause", {"run": 7}]]
