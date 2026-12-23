"""Supervisor (many projects, shared limits, requests), project creation and the dashboard API."""

import json
import re
import subprocess
import threading
import urllib.error
import urllib.request

import pytest

from koi import config as config_mod
from koi import paths
from koi import projects, usage
from koi.engine import Engine
from koi.store import Store
from koi.supervisor import Supervisor, submit_request
from koi.web.assets import page_source

from conftest import FakeRunner, git, write_result
from test_engine import happy_agent


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "koihome"
    monkeypatch.setenv("KOI_HOME", str(h))
    (h / "config").mkdir(parents=True)
    (h / "config" / "koi.yaml").write_text(f"max_parallel: 2\nprojects_root: {tmp_path / 'code'}\ndashboard: false\n")
    return h


def make_repo(tmp_path, name):
    r = tmp_path / "repos" / name
    r.mkdir(parents=True)
    git("init", "-q", "-b", "main", cwd=r)
    git("config", "user.name", "t", cwd=r)
    git("config", "user.email", "t@t", cwd=r)
    (r / "README.md").write_text(name)
    git("add", ".", cwd=r)
    git("commit", "-q", "-m", "init", cwd=r)
    return r


LOW = "using your subscription\nCurrent session: 10% used · resets 3pm (UTC)\nCurrent week (all models): 10% used · resets 7pm (UTC)\n"
HIGH = LOW.replace("10% used · resets 3pm", "95% used · resets 3pm")


def standard(name):
    """These tests drive the planner -> tester pipeline, not the default lean one."""
    with paths.project_config(name).open("a") as f:
        f.write("workflow: standard\n")


def supervisor(usage_text=LOW, agent=happy_agent):
    runners = []

    def factory(cfg, budget):
        r = FakeRunner(agent)
        runners.append(r)
        store = Store(cfg.db_path)
        return Engine(cfg, runner=r, budget=budget, store=store,
                      notifier=lambda *a, **k: store.event(k.get("kind", "notice"), a[0], a[1] if len(a) > 1 else None))

    sup = Supervisor(gcfg=config_mod.load_global(), engine_factory=factory,
                     usage_fetch=lambda: usage.parse(usage_text),
                     smoke_fn=lambda: subprocess.CompletedProcess(
                         [], 0, json.dumps({"projects": {n: "ok" for n in sup.engines}}), ""))
    return sup, runners


def test_projects_share_one_agent_limit_and_one_usage_check(home, tmp_path):
    for name in ("alpha", "beta", "gamma"):
        pdir = projects.init_project(make_repo(tmp_path, name), name)
        board = config_mod.load(pdir.name)
        from koi.board import Board
        Board(board.board_dir).create(f"{name} idea")

    started = []
    paths.global_config().parent.mkdir(parents=True, exist_ok=True)
    paths.global_config().write_text("max_agents_total: 2\n")

    def slow_agent(role, spec):  # runs never finish in this test
        started.append(spec.ticket_id)

    sup, runners = supervisor(agent=slow_agent)
    sup.refresh_projects()
    for e in sup.engines.values():  # keep runs "running"
        e.runner.poll = lambda handle, wd: __import__("koi.runners", fromlist=["RunState"]).RunState(True)
    sup.tick()
    sup.tick()
    assert len(started) == 2  # max_agents_total, across 3 projects
    assert len(sup.engines) == 3
    assert all(e.budget is sup.sub_budget for e in sup.engines.values())  # one usage check for the account


def test_subscription_limit_pauses_all_projects_with_one_notice(home, tmp_path):
    from koi.board import Board

    for name in ("alpha", "beta"):
        pdir = projects.init_project(make_repo(tmp_path, name), name)
        Board(pdir / "board").create("idea")
    sup, runners = supervisor(HIGH)
    sup.tick()
    assert not any(r.started for r in runners)
    assert all(e.paused_until() for e in sup.engines.values())
    pauses = sum(len([x for x in e.store.events(20) if x["kind"] == "pause"]) for e in sup.engines.values())
    assert pauses == 1


def test_full_pipeline_through_supervisor_and_state_file(home, tmp_path):
    from koi.board import Board

    pdir = projects.init_project(make_repo(tmp_path, "solo"), "solo")
    standard("solo")
    t = Board(pdir / "board").create("Build it")
    sup, _ = supervisor()
    for _ in range(12):
        sup.tick()
    assert Board(pdir / "board").get(t.id).status == "ready_to_merge"
    state = json.loads((home / "state" / "state.json").read_text())
    assert state["projects"]["solo"]["state"] == "working"
    assert state["usage"]["windows"][0]["pct"] == 10


def test_requests_create_projects_and_stop_runs(home, tmp_path):
    sup, _ = supervisor()
    submit_request("new_project", name="Habit Tracker", idea="Track daily habits with streaks")
    sup.tick()
    assert (home / "config" / "projects" / "habit-tracker.yaml").exists()
    cfg = config_mod.load("habit-tracker")
    assert cfg.git.auto_merge and (cfg.repo / ".git").exists()
    from koi.board import Board
    assert Board(cfg.board_dir).tickets()[0].status in ("backlog", "in_progress", "planned")
    assert "habit-tracker" in sup.engines
    done = list((home / "state" / "requests" / "done").glob("*.json"))
    assert json.loads(done[0].read_text())["ok"]
    submit_request("bogus")
    sup.tick()
    results = [json.loads(p.read_text()) for p in sorted((home / "state" / "requests" / "done").glob("*.json"))]
    assert results[-1]["ok"] is False


def test_new_project_uses_shared_secrets(home, tmp_path, monkeypatch):
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    projects.init_project(make_repo(tmp_path, "one"), "one")
    shared = home / "config" / "secrets.env"
    shared.write_text("CLAUDE_CODE_OAUTH_TOKEN=sk-test\n")
    (home / "config" / "projects" / "one.env").write_text("GITHUB_TOKEN=gh\n")
    projects.new_project("two", "an idea")
    assert shared.read_text() == "CLAUDE_CODE_OAUTH_TOKEN=sk-test\n"  # not overwritten by the second project
    two = config_mod.load("two")
    assert two.secret("CLAUDE_CODE_OAUTH_TOKEN") == "sk-test"
    assert two.secret("GITHUB_TOKEN") is None  # repo-specific tokens stay with their project
    assert config_mod.load("one").secret("GITHUB_TOKEN") == "gh"


def test_bad_project_names_rejected(home):
    with pytest.raises(projects.ProjectError):
        projects.new_project("../etc")


# ------------------------------------------------------------------ web API
@pytest.fixture
def web(home, tmp_path):
    from koi.web.server import make_server

    projects.init_project(make_repo(tmp_path, "webby"), "webby")
    server = make_server("127.0.0.1", 0, token="tok")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def call(url, body=None, token="tok", host=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Koi-Token"] = token
    if host:
        headers["Host"] = host
    req = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(), headers=headers,
                                 method="GET" if body is None else "POST")
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def test_page_embeds_token_and_lists_projects(web):
    status, html = call(web + "/")
    assert status == 200 and '"tok"' in html
    status, body = call(web + "/api/overview")
    data = json.loads(body)
    assert [p["name"] for p in data["projects"]] == ["webby"]
    assert data["projects"][0]["state"] == "stopped"


def test_page_uses_inline_svg_koi_not_fish_emoji(web):
    status, html = call(web + "/")
    html += call(web + "/app.js")[1]
    assert status == 200
    assert "\U0001F41F" not in html  # the fish emoji renders differently per OS
    brand = html[html.index('class="brand"'):html.index("</div>", html.index('class="brand"'))]
    assert "<svg" in brand and 'aria-hidden="true"' in brand
    assert "FISH_SVG" in html and "pondFish(" in html  # agents in the pond are inline SVG koi
    assert "http://" not in html.replace("http://www.w3.org/2000/svg", "") and "https://" not in html


def test_idea_via_api_creates_backlog_ticket(web, home):
    status, body = call(web + "/api/projects/webby/ideas", {"text": "Add dark mode\nwith a toggle in settings"})
    assert status == 200, body
    detail = json.loads(call(web + "/api/projects/webby")[1])
    assert detail["tickets"][0]["title"] == "Add dark mode"
    assert detail["tickets"][0]["status"] == "backlog"
    assert detail["deps"]["critical_path"] == [detail["tickets"][0]["id"]]
    assert detail["deps"]["nodes"][0]["level"] == 0
    tid = detail["tickets"][0]["id"]
    t = json.loads(call(web + f"/api/projects/webby/tickets/{tid}")[1])
    assert "with a toggle in settings" in t["text"]


def test_posts_need_token_and_localhost(web):
    assert call(web + "/api/projects/webby/pause", {}, token=None)[0] == 403
    assert call(web + "/api/projects/webby/pause", {}, token="wrong")[0] == 403
    assert call(web + "/api/overview", host="evil.example:7777")[0] == 403
    assert call(web + "/api/projects/webby/pause", {})[0] == 200
    assert json.loads(call(web + "/api/overview")[1])["projects"][0]["paused"] is True


def test_unknown_project_and_path_traversal(web):
    assert call(web + "/api/projects/..%2F..%2Fetc")[0] == 404
    assert call(web + "/api/projects/nope")[0] == 404
    assert call(web + "/api/projects/webby/tickets/T-999")[0] == 404


def test_new_project_request_is_queued(web, home):
    status, _ = call(web + "/api/projects", {"mode": "new", "name": "fresh", "idea": "x"})
    assert status == 200
    queued = list((home / "state" / "requests").glob("*.json"))
    assert json.loads(queued[0].read_text())["type"] == "new_project"


def test_transcript_endpoint(web, home):
    cfg = config_mod.load("webby")
    store = Store(cfg.db_path)
    rid = store.add_run("T-001", "programmer", "haiku")
    wd = cfg.runs_dir / f"{rid:05d}-T-001-programmer"
    (wd / "out").mkdir(parents=True)
    (wd / "out" / "stream.jsonl").write_text(json.dumps(
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "hello from the pond"}]}}) + "\n")
    store.update_run(rid, workdir=str(wd))
    data = json.loads(call(web + f"/api/projects/webby/runs/{rid}/transcript")[1])
    assert "hello from the pond" in data["text"] and data["running"]


def test_restart_does_not_see_itself_as_already_running(home, monkeypatch):
    import os

    from koi import cli
    from koi.supervisor import pid_path

    pid_path().parent.mkdir(parents=True, exist_ok=True)
    pid_path().write_text(str(os.getpid()))
    assert cli._pid_alive() is None


def _prio(web, tid):
    return {t["id"]: t["priority"] for t in json.loads(call(web + "/api/projects/webby")[1])["tickets"]}[tid]


def test_idea_priority_validation(web):
    url = web + "/api/projects/webby/ideas"
    for bad in (0, 6, "x", 2.5, True, [1]):
        assert call(url, {"text": "x", "priority": bad})[0] == 400, bad
    assert call(url, {"text": "a", "priority": 2})[0] == 200
    assert call(url, {"text": "b", "priority": "4"})[0] == 200
    assert call(url, {"text": "c", "urgent": True})[0] == 200
    assert call(url, {"text": "d"})[0] == 200
    assert call(url, {"text": "e", "urgent": True, "priority": 5})[0] == 200
    got = {t["title"]: t["priority"] for t in json.loads(call(web + "/api/projects/webby")[1])["tickets"]}
    assert got == {"a": 2, "b": 4, "c": 1, "d": 3, "e": 5}


def test_set_ticket_priority_action(web, home):
    from koi.board import Board
    from koi.web.server import load_project

    call(web + "/api/projects/webby/ideas", {"text": "idea"})
    tid = json.loads(call(web + "/api/projects/webby")[1])["tickets"][0]["id"]
    url = web + f"/api/projects/webby/tickets/{tid}/priority"
    assert call(url, {"priority": 1}, token=None)[0] == 403
    for bad in (None, 0, 6, "x", 2.5, True):
        assert call(url, {"priority": bad})[0] == 400, bad
    assert call(url, {})[0] == 400
    assert call(web + "/api/projects/webby/tickets/T-999/priority", {"priority": 2})[0] == 404
    assert _prio(web, tid) == 3
    assert call(url, {"priority": 5})[0] == 200
    assert _prio(web, tid) == 5
    assert "priority: 5" in json.loads(call(web + f"/api/projects/webby/tickets/{tid}")[1])["text"]
    Board(load_project("webby").board_dir).update(tid, status="in_progress")
    assert call(url, {"priority": 2})[0] == 400
    assert _prio(web, tid) == 5


def test_page_has_priority_selector_not_urgent_checkbox(web):
    html = call(web + "/")[1] + call(web + "/app.js")[1]
    assert "ideaPriority" in html and "ideaUrgent" not in html


def test_board_sorts_by_priority_and_shows_it_on_cards_and_drawer(web):
    url = web + "/api/projects/webby/ideas"
    for text, prio in [("low", 5), ("urgent", 1), ("normal", 3)]:
        assert call(url, {"text": text, "priority": prio})[0] == 200
    tickets = json.loads(call(web + "/api/projects/webby")[1])["tickets"]
    assert {t["title"]: t["priority"] for t in tickets} == {"low": 5, "urgent": 1, "normal": 3}
    html = call(web + "/")[1] + call(web + "/app.js")[1]
    # column sort: priority ascending, then ticket number; done column keeps its newest-first order
    assert "function byPriority(a,b)" in html and "[...ts].sort(byPriority)" in html
    assert 'if (st==="done") ts = ts.slice(-12).reverse();' in html
    assert "function prioOf(t){ return Number(t.priority)||3; }" in html
    # card and drawer both show the P<n> tag; the sheet's status tags carry it, the cost section follows
    assert 'prioTag(t),' in html
    drawer = html[html.index('sec("Status and next step"'):]
    assert drawer.index("prioTag(t)") < drawer.index("money(t.cost)")


def test_board_fits_the_window_and_long_columns_scroll_inside(web):
    html = call(web + "/")[1] + call(web + "/app.js")[1]
    css = call(web + "/koi.css")[1]
    # the panel is as tall as the window under the sticky header; only the card lists scroll
    assert "#projPanel{display:flex;flex-direction:column;height:calc(100vh - var(--hdr,76px) - 20px)" in css
    assert ".board{flex:1;min-height:0;" in css and "overflow-y:hidden" in css
    assert ".col{" in css and "min-height:0;overflow:hidden" in css
    assert ".cards{flex:1;min-height:0;overflow-y:auto" in css
    # hidden tabs really hide (the board's display rule used to override the hidden attribute)
    assert "[hidden]{display:none!important}" in css
    # each column's tickets live in its own scroll container; the header height feeds the layout
    assert 'el("div",{class:"cards", "data-st":st})' in html
    assert 'setProperty("--hdr"' in html and "ResizeObserver" in html


def test_release_endpoint_and_info(web, home):
    cfg = config_mod.load("webby")
    from koi.board import Board
    b = Board(cfg.board_dir)
    t = b.create("Shipped thing")
    b.update(t.id, status="done")
    Store(cfg.db_path).set("unreleased_tickets", json.dumps([t.id, "T-999"]))
    info = json.loads(call(web + "/api/projects/webby")[1])["release"]
    assert info["unreleased"] == [{"id": t.id, "title": "Shipped thing"}]
    assert info["last_tag"] is None and info["release_branch"] == cfg.git.release_branch
    assert info["decision"] is None and info["rules"]["release_every"] == cfg.git.release_every
    Store(cfg.db_path).set("release_last_decision", json.dumps({"at": "2026-12-10T10:00:00+00:00", "action": "wait",
                                                                "reason": "only docs"}))
    info = json.loads(call(web + "/api/projects/webby")[1])["release"]
    assert info["decision"]["reason"] == "only docs" and info["rules"]["mode"] == cfg.git.release
    assert call(web + "/api/projects/webby/release", {"version": "nope"})[0] == 400
    assert call(web + "/api/projects/webby/release", {}, token="bad")[0] == 403
    assert call(web + "/api/projects/nope/release", {})[0] == 404
    assert call(web + "/api/projects/webby/release", {"version": "1.2.3"})[0] == 200
    req = json.loads(next((home / "state" / "requests").glob("*.json")).read_text())
    assert req["type"] == "release" and req["project"] == "webby" and req["version"] == "1.2.3"


def test_supervisor_release_request_reports_errors(home, tmp_path):
    projects.init_project(make_repo(tmp_path, "rel"), "rel")
    sup, _ = supervisor()
    sup.tick()
    submit_request("release", project="rel")
    sup.tick()
    last = json.loads(sorted((home / "state" / "requests" / "done").glob("*.json"))[-1].read_text())
    assert last["ok"] is False and "release failed" in last["message"]


def _blocked_ticket(web, log_lines, status="needs_human", **meta):
    from koi.board import Board
    from koi.web.server import load_project

    call(web + "/api/projects/webby/ideas", {"text": "idea"})
    tid = json.loads(call(web + "/api/projects/webby")[1])["tickets"][0]["id"]
    board = Board(load_project("webby").board_dir)
    for line in log_lines:
        board.update(tid, log=line)
    board.update(tid, status=status, **meta)
    return tid, board


def _detail(web, tid):
    return json.loads(call(web + f"/api/projects/webby/tickets/{tid}")[1])


def test_blocked_info_for_needs_human_ticket(web):
    tid, _ = _blocked_ticket(web, ["needs human: old reason",
                                   "needs human: planner has questions: Which DB?; Keep v1 API?"],
                             return_to="planned")
    b = _detail(web, tid)["blocked"]
    assert b["reason"] == "planner has questions: Which DB?; Keep v1 API?"
    assert b["questions"] == ["Which DB?", "Keep v1 API?"]
    assert b["return_to"] == "planned"


def test_blocked_info_without_questions_or_return_to(web):
    tid, _ = _blocked_ticket(web, ["needs human: programmer needs a decision"])
    b = _detail(web, tid)["blocked"]
    assert b == {"reason": "programmer needs a decision", "questions": [], "return_to": None}


def test_blocked_is_null_for_other_statuses(web):
    tid, _ = _blocked_ticket(web, ["needs human: x"], status="planned")
    assert _detail(web, tid)["blocked"] is None


def test_answering_a_blocked_ticket_goes_through_retry_note(web):
    tid, board = _blocked_ticket(web, ["needs human: planner has questions: Which DB?"], return_to="in_progress")
    assert call(web + f"/api/projects/webby/tickets/{tid}/retry", {"note": "Use SQLite"})[0] == 200
    d = _detail(web, tid)
    assert d["blocked"] is None and d["status"] == "in_progress"
    assert "human note: Use SQLite" in d["text"]


def test_page_has_blocked_panel(web):
    html = call(web + "/")[1] + call(web + "/app.js")[1]
    assert "Needs your decision" in html
    assert "Send answer & continue" in html and "waiting for you" in html


def test_page_token_line_matches_client_refresh_regex(web):
    # the dashboard's refreshToken() (static/js/core.js) reads the token back from "/" with this same pattern.
    import re
    status, html = call(web + "/")
    assert status == 200
    assert 'let TOKEN = "tok";' in html
    assert re.search(r'(?:const|let) TOKEN = "([^"]+)"', html).group(1) == "tok"


def test_bad_token_post_is_403_without_reload_wording(web, home):
    status, body = call(web + "/api/projects/webby/ideas", {"text": "x"}, token="stale")
    assert status == 403
    assert json.loads(body)["error"] == "missing or wrong token"
    assert "reload" not in body


def test_wrong_host_post_is_still_rejected(web, home):
    status, body = call(web + "/api/projects/webby/ideas", {"text": "x"}, token="tok", host="evil.example")
    assert status == 403
    assert "localhost" in json.loads(body)["error"]


def test_front_end_refetches_token_once_on_403():
    html = page_source()
    assert "let TOKEN" in html and "async function refreshToken" in html
    api_src = html[html.index("async function api("):html.index("function toast(")]
    assert api_src.count("refreshToken()") == 1 and api_src.count("fetch(path, requestOpts(body, method))") == 2


def test_history_and_commit_detail(web, tmp_path):
    repo = tmp_path / "repos" / "webby"
    st, body = call(web + "/api/projects/webby/history")
    h = json.loads(body)
    assert st == 200 and "init" in [c["subject"] for c in h["commits"]] and h["head"] == h["commits"][0]["sha"]
    (repo / "b.txt").write_text("x")
    git("add", ".", cwd=repo)
    git("commit", "-q", "-m", "second", cwd=repo)
    h2 = json.loads(call(web + "/api/projects/webby/history")[1])
    assert h2["commits"][0]["subject"] == "second" and h2["head"] != h["head"]
    st, body = call(web + f"/api/projects/webby/commits/{h2['head']}")
    d = json.loads(body)
    assert st == 200 and d["message"] == "second" and "b.txt" in d["stat"]
    assert call(web + "/api/projects/webby/commits/abcdef1")[0] == 404
    assert call(web + "/api/projects/nope/history")[0] == 404


def test_gitops_log_show(tmp_path):
    from koi import gitops
    empty = tmp_path / "e"
    empty.mkdir()
    git("init", "-q", "-b", "main", cwd=empty)
    assert gitops.log(empty) == []
    repo = make_repo(tmp_path, "g")
    git("branch", "feat", cwd=repo)
    c = gitops.log(repo)
    assert len(c) == 1 and any("feat" in r for r in c[0]["refs"])
    for bad in ("--output=x", "zz", "abc"):
        with pytest.raises(ValueError):
            gitops.show(repo, bad)
    assert gitops.show(repo, c[0]["sha"])["message"] == "init"


def test_page_has_history_tab(web):
    html = call(web + "/")[1] + call(web + "/app.js")[1]
    assert 'data-tab="history"' in html and 'id="tab-history"' in html


# ------------------------------------------------------------ disk usage (top bar)
@pytest.fixture
def disk(monkeypatch):
    from koi.web import api_board, server as srv

    monkeypatch.setitem(srv._disk_cache, "home", None)  # no walk result carried over from another test
    clock = {"now": 1000.0}
    monkeypatch.setattr(api_board, "_clock", lambda: clock["now"])  # disk_usage reads it in api_board (T-351)
    return srv, clock


def _tree_sum(root):
    import os

    return sum(os.path.getsize(os.path.join(d, f)) for d, _, fs in os.walk(root) for f in fs
               if not os.path.islink(os.path.join(d, f)))


def test_overview_reports_size_of_whole_koi_home(web, home, disk):
    (home / "projects" / "deep").mkdir(parents=True)
    (home / "projects" / "deep" / "run.jsonl").write_bytes(b"x" * 4321)
    data = json.loads(call(web + "/api/overview")[1])
    assert data["disk"]["bytes"] == _tree_sum(home)
    assert data["disk"]["bytes"] >= 4321
    assert data["disk"]["checked"]


def test_disk_walk_is_cached_for_ten_minutes(web, home, disk):
    srv, clock = disk
    first = json.loads(call(web + "/api/overview")[1])["disk"]["bytes"]
    (home / "big.bin").write_bytes(b"y" * 5000)
    clock["now"] += 599
    assert json.loads(call(web + "/api/overview")[1])["disk"]["bytes"] == first  # polls inside the TTL reuse it
    clock["now"] += 1
    assert json.loads(call(web + "/api/overview")[1])["disk"]["bytes"] == first + 5000


def test_disk_walk_does_not_follow_symlinks_and_survives_missing_paths(home, tmp_path, disk):
    srv, _ = disk
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "huge.bin").write_bytes(b"z" * 10000)
    (home / "link").symlink_to(outside, target_is_directory=True)
    (home / "file-link").symlink_to(outside / "huge.bin")
    (home / "a.txt").write_bytes(b"a" * 7)
    assert srv._tree_bytes(home) == _tree_sum(home)  # regular files only, symlinks skipped
    assert srv._tree_bytes(home) < 10000 and srv._tree_bytes(home) >= 7
    assert srv._tree_bytes(tmp_path / "does-not-exist") == 0


def test_header_shows_size_next_to_meters(web):
    html = call(web + "/")[1] + call(web + "/app.js")[1]
    assert 'id="disk"' in html and 'title="Size of ~/.koi' in html
    assert html.index('id="meters"') < html.index('id="disk"') < html.index('id="stopall"')
    assert "function bytes(n)" in html


# ------------------------------------------------------------ history snapshot (Docker dashboard)
def test_supervisor_writes_history_only_when_refs_change(home, tmp_path, monkeypatch):
    from koi import paths, supervisor as supmod

    repo = make_repo(tmp_path, "snap")
    projects.init_project(repo, "snap")
    sup, _ = supervisor()
    monkeypatch.setattr(supmod, "HISTORY_MIN_SECONDS", 0)
    sup.refresh_projects()
    e = sup.engines["snap"]
    f = paths.history_json("snap")
    assert not f.exists()
    assert sup.write_history(e) and f.exists()
    data = json.loads(f.read_text())
    assert "init" in [c["subject"] for c in data["commits"]] and data["head"] in data["details"] and data["updated"]
    assert not sup.write_history(e)  # refs unchanged: no rewrite
    git("tag", "v1", cwd=repo)
    (repo / "b.txt").write_text("x")
    git("add", ".", cwd=repo)
    git("commit", "-q", "-m", "second", cwd=repo)
    assert sup.write_history(e)
    data = json.loads(f.read_text())
    assert data["commits"][0]["subject"] == "second" and [t["name"] for t in data["tags"]] == ["v1"]
    monkeypatch.setattr(supmod, "HISTORY_MIN_SECONDS", 3600)  # throttled even when refs change
    git("branch", "koi/T-001-x", cwd=repo)
    assert not sup.write_history(e)


def test_history_tick_survives_git_failure(home, tmp_path):
    repo = make_repo(tmp_path, "broken")
    projects.init_project(repo, "broken")
    sup, _ = supervisor()
    sup.tick()
    import shutil
    shutil.rmtree(repo)
    sup.tick()  # must not raise


def test_dashboard_serves_snapshot_without_repo(web, home, tmp_path, monkeypatch):
    import shutil
    from koi import paths, supervisor as supmod

    sup, _ = supervisor()
    monkeypatch.setattr(supmod, "HISTORY_MIN_SECONDS", 0)
    sup.refresh_projects()
    assert call(web + "/api/projects/webby/history")[0] == 200
    sup.write_history(sup.engines["webby"])
    sup.write_state()
    shutil.rmtree(tmp_path / "repos" / "webby")  # the container cannot see the repo
    h = json.loads(call(web + "/api/projects/webby/history")[1])
    assert h["source"] == "snapshot" and not h["stale"] and "init" in [c["subject"] for c in h["commits"]] and h["updated"]
    st, body = call(web + f"/api/projects/webby/commits/{h['head']}")
    assert st == 200 and json.loads(body)["sha"] == h["head"]
    assert call(web + f"/api/projects/webby/commits/{h['head'][:7]}")[0] == 200
    assert call(web + "/api/projects/webby/commits/abcdef1")[0] == 404
    sup.write_state(running=False)
    h = json.loads(call(web + "/api/projects/webby/history")[1])
    assert h["stale"] and "start koi" in h["note"] and "--local" not in h["note"]
    paths.history_json("webby").unlink()
    h = json.loads(call(web + "/api/projects/webby/history")[1])
    assert h["commits"] == [] and "Start koi" in h["note"]


def test_no_dash_local_history_message():
    from pathlib import Path
    root = Path(__file__).parents[1] / "src/koi/web"
    assert "dash --local" not in (root / "server.py").read_text() + page_source()


def test_broken_ticket_does_not_break_dashboard(web, home):
    board_dir = paths.board_dir("webby")
    board_dir.mkdir(parents=True, exist_ok=True)
    (board_dir / "T-061-bad.md").write_text("---\nid: T-061\ntitle: [a\n---\n\nbody\n")
    status, body = call(web + "/api/projects/webby")
    data = json.loads(body)
    assert status == 200 and data["broken"][0]["file"] == "T-061-bad.md" and data["broken"][0]["line"] == 3
    status, body = call(web + "/api/projects/webby/tickets/T-061")
    assert status == 422 and "T-061-bad.md" in json.loads(body)["error"]


def test_broken_unreleased_ticket_does_not_break_project_detail(web, home):
    cfg = config_mod.load("webby")
    from koi.board import Board
    b = Board(cfg.board_dir)
    t = b.create("Shipped thing")
    b.update(t.id, status="done")
    Store(cfg.db_path).set("unreleased_tickets", json.dumps([t.id]))
    t.path.write_text(f"---\nid: {t.id}\ntitle: [a\nstatus: done\n---\n")
    status, body = call(web + "/api/projects/webby")
    assert status == 200 and json.loads(body)["release"]["unreleased"] == []


def test_api_detect_fixture_repo_and_non_repo(web, tmp_path):
    repo = make_repo(tmp_path, "det")
    (repo / "Makefile").write_text("test:\n\tpytest -q\n")
    status, text = call(web + "/api/detect", {"repo": str(repo)})
    d = json.loads(text)
    assert status == 200 and "error" not in d and d["base_branch"] == "main" and "verify_command" in d
    plain = tmp_path / "plain"
    plain.mkdir()
    assert "error" in json.loads(call(web + "/api/detect", {"repo": str(plain)})[1])
    assert "error" in json.loads(call(web + "/api/detect", {"repo": str(tmp_path / "missing")})[1])
    assert call(web + "/api/detect", {"repo": str(repo)}, token="bad")[0] == 403


def test_add_request_carries_edited_values_and_rejects_bad_runner(web, home, tmp_path):
    repo = make_repo(tmp_path, "edited")
    body = {"mode": "add", "repo": str(repo), "verify": "make check", "base_branch": "main",
            "work_branch": "dev", "runner": "local"}
    assert call(web + "/api/projects", {**body, "runner": "podman"})[0] == 400
    for bad in ("a: b", "x\nverify_command: rm", "dev # note", "-x", "a..b"):
        assert call(web + "/api/projects", {**body, "work_branch": bad})[0] == 400
        assert call(web + "/api/projects", {**body, "base_branch": bad})[0] == 400
    assert call(web + "/api/projects", body)[0] == 200
    req = json.loads(next((home / "state" / "requests").glob("*.json")).read_text())
    assert (req["verify"], req["work_branch"], req["runner"]) == ("make check", "dev", "local")


def test_handle_add_project_with_and_without_extra_keys(home, tmp_path):
    sup, _ = supervisor()
    a, b = make_repo(tmp_path, "plainadd"), make_repo(tmp_path, "richadd")
    sup.handle_request({"type": "add_project", "repo": str(a)})
    sup.handle_request({"type": "add_project", "repo": str(b), "verify": 'make "x"', "base_branch": "main",
                        "work_branch": "dev", "runner": "local"})
    plain, rich = config_mod.load("plainadd"), config_mod.load("richadd")
    assert plain.git.work_branch == "koi/dev" and plain.runner.kind == "docker"
    assert rich.git.work_branch == "dev" and rich.runner.kind == "local" and rich.git.verify_command == 'make "x"'


def test_ticket_detail_has_split_summary(web):
    tid, board = _blocked_ticket(web, [], status="split")
    board.create("Part one", status="done", parent=tid)
    board.create("Part two", parent=tid)
    assert _detail(web, tid)["split_summary"].endswith(", 1 of 2 done")
    rows = json.loads(call(web + "/api/projects/webby")[1])["tickets"]
    assert [r["split_summary"] for r in rows if r["id"] == tid][0].startswith("split into ")


@pytest.mark.parametrize("total,expected", [(None, 6), (4, 4)])
def test_max_agents_total_caps_all_projects(home, tmp_path, total, expected):
    from koi.board import Board
    paths.global_config().write_text("defaults:\n  billing: {max_parallel: 3}\n  roles: {programmer: {max_parallel: 3}}\n"
                                     + ("" if total is None else f"max_agents_total: {total}\n"))
    for name in ("alpha", "beta"):
        pdir = projects.init_project(make_repo(tmp_path, name), name, billing="api")  # no shared usage gate
        yml = paths.project_config(name)  # init writes max_parallel explicitly; drop it so the machine default applies
        yml.write_text("".join(l for l in yml.read_text().splitlines(True) if not l.startswith("  max_parallel:")))
        standard(name)
        for i in range(3):
            Board(pdir / "board").create(f"{name} idea {i}", status="planned", role="programmer", touches=[f"f{i}.py"])
    started = []
    sup, _ = supervisor(agent=lambda role, spec: started.append(spec.ticket_id))
    sup.refresh_projects()
    for e in sup.engines.values():
        e.runner.poll = lambda handle, wd: __import__("koi.runners", fromlist=["RunState"]).RunState(True)
    for _ in range(8):
        sup.tick()
    assert len(started) == expected


def _gate_info_after_tick(home, tmp_path, text):
    from koi.board import Board

    pdir = projects.init_project(make_repo(tmp_path, "solo"), "solo")
    standard("solo")
    Board(pdir / "board").create("idea")
    sup, _ = supervisor(text)
    sup.tick()
    sup.write_state()
    return json.loads((home / "state" / "state.json").read_text())


def test_state_has_gate_info_when_full(home, tmp_path):
    state = _gate_info_after_tick(home, tmp_path, LOW)
    gi = state["gate_info"]
    assert gi["kind"] == "full" and gi["allowed"] == gi["max"] and gi["resume_at"] is None
    assert gi["message"] and state["gate"]  # `gate` string unchanged


def test_state_has_gate_info_when_paused(home, tmp_path):
    state = _gate_info_after_tick(home, tmp_path, HIGH)
    gi = state["gate_info"]
    assert gi["allowed"] == 0 and gi["kind"] == "stop_line" and gi["setting"] == "billing.reserve_for_me"
    assert gi["resume_at"] and "95%" in gi["message"]


def test_gate_info_cleared_when_idle(home, tmp_path):
    from koi.board import Board

    pdir = projects.init_project(make_repo(tmp_path, "solo"), "solo")
    standard("solo")
    t = Board(pdir / "board").create("idea")
    sup, _ = supervisor(HIGH)
    sup.tick()
    assert sup.last_gate_info["kind"] == "stop_line"
    Board(pdir / "board").update(t.id, status="done")
    sup.tick()
    assert sup.last_gate_info is None


def test_gate_info_reports_api_cap_when_subscription_is_full(home, tmp_path):
    """Subscription not limiting (full) + an API project paused by per_day_usd: report the API gate."""
    from koi.board import Board

    for name, billing in (("subby", "subscription"), ("paid", "api")):
        pdir = projects.init_project(make_repo(tmp_path, name), name, billing=billing)
        Board(pdir / "board").create(f"{name} idea")
    yml = paths.project_config("paid")
    yml.write_text(yml.read_text().replace("per_day_usd: 30", "per_day_usd: 0", 1))
    sup, _ = supervisor(LOW)
    sup.tick()
    gi = sup.last_gate_info
    assert gi["kind"] == "api_cap" and gi["allowed"] == 0 and gi["setting"] == "billing.per_day_usd"


def test_gate_info_month_cap_names_per_month_setting(home, tmp_path):
    """A monthly API cap must point the human at billing.per_month_usd, not the daily key."""
    from koi.board import Board

    for name, billing in (("subby", "subscription"), ("paid", "api")):
        pdir = projects.init_project(make_repo(tmp_path, name), name, billing=billing)
        Board(pdir / "board").create(f"{name} idea")
    yml = paths.project_config("paid")
    text = yml.read_text()
    assert "per_month_usd:" in text
    yml.write_text(re.sub(r"per_month_usd: [0-9.]+", "per_month_usd: 0", text, count=1))
    sup, _ = supervisor(LOW)
    sup.tick()
    gi = sup.last_gate_info
    assert gi["kind"] == "api_cap" and gi["allowed"] == 0 and gi["setting"] == "billing.per_month_usd"


def test_gate_info_message_uses_max_agents_total_cap(home):
    """slow_band / pace messages show the max_agents_total ceiling when it is below max_parallel."""
    from koi.budget import Gate

    paths.global_config().write_text("max_agents_total: 2\n")
    sup, _ = supervisor(LOW)
    g = Gate(1, "slow", kind="slow_band", setting="billing.slow_band",
             message="Slowed to 1 of 3 agents: usage high (billing.slow_band)")
    gi = sup._gate_info(g, 3)
    assert gi["max"] == 2 and "1 of 2 agents" in gi["message"] and gi["setting"] == "billing.slow_band"


# ---- T-323: finish-before-starting (T-300) must hold on the supervisor path `koi up` uses

def _fin_sup(home, tmp_path, names=("alpha",), total=1, max_parallel=1):
    from koi.board import Board

    paths.global_config().parent.mkdir(parents=True, exist_ok=True)
    paths.global_config().write_text(f"max_agents_total: {total}\n")
    for n in names:
        projects.init_project(make_repo(tmp_path, n), n)
        standard(n)
    sup, _ = supervisor()
    sup.refresh_projects()
    started, merged = [], []
    for e in sup.engines.values():
        busy = []  # a started resolver occupies a slot, like a real run
        real = e.store.active_runs
        e.store.active_runs = lambda real=real, busy=busy: real() + busy
        e.cfg.git.auto_merge = True
        e.cfg.limits.conflict_resolver = True
        e.cfg.billing.max_parallel = max_parallel
        e.try_start = lambda t, role, e=e: started.append((e.cfg.name, t.id, role)) or True

        def merge(t, e=e):
            merged.append((e.cfg.name, t.id))
            busy.append({"role": "resolver", "ticket_id": t.id, "tool": "claude", "workdir": "/none"})
            e._unpark_merge(t.id)
        e.merge = merge
    return sup, started, merged


def _park(e, title="Merging one"):
    m = e.board.create(title, status="ready_to_merge", role="programmer", branch="koi/m")
    e._parked_merge[m.id] = {"why": "no free slot"}
    return m


def test_supervisor_parked_merge_resolver_starts_before_reviewer(home, tmp_path):
    sup, started, merged = _fin_sup(home, tmp_path)
    e = sup.engines["alpha"]
    m = _park(e)
    e.board.create("Review me", status="in_review", role="reviewer", priority=1)
    e.board.create("Build me", status="planned", role="programmer", priority=1)
    sup.schedule()
    assert merged == [("alpha", m.id)]
    assert started == []  # the only slot went to the resolver (now "running" only in the fake merge)


def test_supervisor_blocked_resolver_reserves_slot(home, tmp_path):
    sup, started, merged = _fin_sup(home, tmp_path, total=2, max_parallel=2)
    e = sup.engines["alpha"]
    m = _park(e)
    e._resolver_blocker = lambda active=None: "no free resolver slot"
    e.board.create("One", status="planned", role="programmer", priority=1)
    e.board.create("Two", status="planned", role="programmer", priority=1, touches=["x"])
    sup.schedule()
    assert merged == []
    assert e.store.get("resolver_reserved") == m.id
    assert len(started) == 1  # one of two slots is held for the resolver


def test_supervisor_reserved_slot_not_counted_twice_once_resolver_runs(home, tmp_path):
    sup, started, merged = _fin_sup(home, tmp_path, total=2, max_parallel=2)
    e = sup.engines["alpha"]
    _park(e)
    e.board.create("One", status="planned", role="programmer", priority=1)
    sup.schedule()  # resolver starts (fake merge unparks): nothing reserved, the build gets a slot
    assert len(merged) == 1 and len(started) == 1
    assert e.store.get("resolver_reserved") is None


def test_supervisor_max_merging_holds_builds_not_planning(home, tmp_path):
    sup, started, merged = _fin_sup(home, tmp_path, total=3, max_parallel=3)
    e = sup.engines["alpha"]
    e.cfg.limits.max_merging = 0
    e.cfg.limits.plan_ahead = 10
    e.board.create("Merging", status="ready_to_merge", role="programmer", branch="koi/m")
    e.board.create("Build", status="planned", role="programmer", priority=1)
    e.board.create("Idea", status="backlog", priority=3)
    sup.schedule()
    roles = [s[2] for s in started]
    assert "planner" in roles and "programmer" not in roles


def test_supervisor_two_projects_global_cap_reserved_for_resolver(home, tmp_path):
    sup, started, merged = _fin_sup(home, tmp_path, names=("alpha", "beta"), total=1)
    a, b = sup.engines["alpha"], sup.engines["beta"]
    _park(a)
    a._resolver_blocker = lambda active=None: "no free resolver slot"
    b.board.create("B build", status="planned", role="programmer", priority=1)
    sup.schedule()
    assert started == []  # A's resolver holds the only global slot
    a._resolver_blocker = lambda active=None: None
    sup.schedule()
    assert [m[0] for m in merged] == ["alpha"] and started == []


def test_supervisor_resolver_waits_when_global_cap_full(home, tmp_path):
    sup, started, merged = _fin_sup(home, tmp_path, names=("alpha", "beta"), total=1)
    a, b = sup.engines["alpha"], sup.engines["beta"]
    _park(a)
    b.store.active_runs = lambda: [{"role": "programmer", "ticket_id": "T-001", "tool": "claude", "workdir": "/none"}]
    sup.schedule()
    assert merged == [] and started == []  # max_agents_total already full: the resolver does not start


def test_supervisor_bug_ranks_before_higher_priority_feature(home, tmp_path):
    sup, started, merged = _fin_sup(home, tmp_path)
    e = sup.engines["alpha"]
    e.board.create("Feature", status="planned", role="programmer", priority=1)
    bug = e.board.create("Bug", status="planned", role="programmer", priority=2, kind="bug")
    sup.schedule()
    assert [s[1] for s in started] == [bug.id]


def test_gate_running_is_counted_across_projects(home, tmp_path):
    """T-298: one subscription budget limits every project, so its gate counts runs in all of them."""
    from koi.budget import Gate
    for name in ("alpha", "beta"):
        projects.init_project(make_repo(tmp_path, name), name)
    sup, _ = supervisor()
    sup.refresh_projects()
    a, b = sup.engines["alpha"], sup.engines["beta"]
    a.store.add_run("T-001", "programmer", "sonnet")
    b.store.add_run("T-001", "programmer", "sonnet")
    b.store.add_run("T-002", "programmer", "sonnet")
    assert sup.running_total() == 3
    gi = sup._gate_info(Gate(1, "why", kind="slow_band", message="m", numbers="n"), 3, sup.running_total())
    assert gi["running"] == 3 and gi["numbers"] == "n"
    assert a.running_for_gate() == 1  # before schedule(): this project only
    sup.schedule()
    assert a.running_total is not None and a.running_for_gate() == 3 and b.running_for_gate() == 3
    a.note_gate(Gate(1, "slow now", kind="slow_band", message="Slowed to 1 of 3 agents: m", numbers="n"))
    d = [x for x in a.store.decisions() if x["kind"] == "pacing"][0]
    assert d["reason"].startswith("Slowing down: 3 agents running, no new agent starts until 2 finish")


def test_gate_running_ignores_api_projects(home, tmp_path):
    """T-298: API-billed projects never use the subscription allowance, so their runs are not in its count."""
    from koi.budget import Gate
    for name in ("alpha", "beta"):
        projects.init_project(make_repo(tmp_path, name), name)
    sup, _ = supervisor()
    sup.refresh_projects()
    a, b = sup.engines["alpha"], sup.engines["beta"]
    b.budget = object()  # beta is on API billing: a different budget than the shared subscription one
    a.store.add_run("T-001", "programmer", "sonnet")
    b.store.add_run("T-001", "programmer", "sonnet")
    b.store.add_run("T-002", "programmer", "sonnet")
    assert a.budget is sup.sub_budget
    assert sup.running_total() == 1
    sup.schedule()
    assert a.running_for_gate() == 1 and b.running_for_gate() == 2  # b: its own count
    assert sup._gate_info(Gate(1, "w"), 3, len(b.store.active_runs()))["running"] == 2
