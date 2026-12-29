"""T-487: `koi status`, `koi get tickets`, `koi get usage` and `koi logs --events` at a glance, in every state koi can be in."""
import datetime as dt
import json
import re

import pytest

from koi import autoideas, cli, config as config_mod, paths, projects, textfmt, usage
from koi.board import Board
from koi.store import Store
from koi.views import events, status, usage as usage_view

import glance_sample

NOW = dt.datetime.now(dt.timezone.utc)


def windows(state="slow"):
    return [{"name": "session", "pct": 36, "passed": 19, "target": 13, "ahead": 23, "state": state,
             "resets": (NOW + dt.timedelta(hours=4)).isoformat()},
            {"name": "week", "pct": 3, "passed": 20, "target": 14, "ahead": -11, "state": "ok",
             "resets": (NOW + dt.timedelta(days=5)).isoformat()}]


def gate():
    return {"kind": "session_pace", "cause": "session_pace", "allowed": 1, "max": 2, "message": "Session pacing",
            "numbers": "session 36% used", "setting": "billing.pace", "windows": windows()}


FACTS = {"running": 1, "max": 2, "windows": windows()}
AGENT = {"id": "T-1", "ticket": "T-1", "role": "builder", "ai": True}
CHECK = {"id": "T-2", "ticket": "T-2", "role": "merge", "ai": False, "activity": "run:2"}


def runs(store, *rows):
    """The saved queue: the one source for what runs."""
    store.set("queue", json.dumps({"running": list(rows)}))


@pytest.fixture
def one(cfg):
    board, store = Board.for_config(cfg), Store(cfg.db_path)
    board.create("Build it", status="planned", priority=1)
    return cfg, store, board


@pytest.fixture
def sample(repo, tmp_path, monkeypatch):
    monkeypatch.setenv("KOI_HOME", str(tmp_path / "home"))
    cfg = glance_sample.build(tmp_path / "home", repo)
    raw = Store(cfg.db_path).get("sample_usage")
    monkeypatch.setattr(usage, "fetch_raw", lambda *a, **k: raw)
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: 1)
    monkeypatch.chdir(repo)
    return cfg


def koi(capsys, *argv):
    assert not cli.main(["-p", "shop", "--no-input", *argv])
    return capsys.readouterr().out


def test_the_sample_fits_and_names_every_reason_once(sample, capsys, monkeypatch):
    ids = {t.id for t in Board.for_config(sample).tickets()}
    for width, unicode in ((80, True), (80, False), (120, True), (120, False)):  # one sample: it is slow to build
        monkeypatch.setattr(textfmt, "width", lambda: width)
        monkeypatch.setattr(textfmt, "symbols", lambda: unicode)
        for argv in (["status"], ["status", "-a"], ["get", "tickets"], ["get", "usage"], ["logs", "--events"]):
            out, at = koi(capsys, *argv), (width, unicode, argv)
            assert max(map(len, out.splitlines())) <= width, at
            assert all(ln == ln.rstrip() for ln in out.splitlines()), at
            assert set(re.findall(r"T-\d+", out)) <= ids, at
            assert unicode or out.isascii(), at
            if argv[0] in ("status", "ls"):
                assert "waits:" not in out and "billing." not in out and "pacing" not in out.lower(), at
        out = koi(capsys, "status")
        assert out.count("slow") == 1 and out.count("T-34") == 2  # it runs, and T-23 or T-24 waits for it
        assert "koi job run deploy" in out and "more: koi get todo" in out and "more: koi get tickets" in out
        assert ("■□ 1/2" if unicode else "#- 1/2") in out.splitlines()[0]


def test_status_and_usage_draw_the_same_bar(sample, capsys):
    bar = "[###|####-------------]  36%"
    assert bar in koi(capsys, "status") and bar in koi(capsys, "get", "usage")


def test_all_lists_every_open_ticket(sample, capsys):
    out = koi(capsys, "status", "-a")
    waiting = [t.id for t in Board.for_config(sample).tickets() if t.status not in ("done", "needs_human")]
    assert all(i in out for i in waiting) and "more: koi get tickets" not in out


def test_running_names_a_limit_the_bars_do_not_show(one):
    runs(one[1], AGENT)
    out = status.render(*one, True, gate_info=gate(), speed=FACTS)
    assert out.splitlines()[0] == "koi test  * running   agents #- 1/2   needs you 0"
    held = [{"code": "role_limit", "count": 1, "role": "tester", "used": 1, "limit": 1, "setting": "x"}]
    out = status.render(*one, True, speed={**FACTS, "windows": windows("ok"), "held": held})
    assert "agents #- 1/2 role limit" in out.splitlines()[0]


def test_a_command_stage_is_no_agent(one):
    """It takes a slot (`speed.running`, `store.active_runs`), but the header counts what the NOW rows show."""
    cfg, store, board = one
    board.create("Second", status="planned")
    store.add_run("T-1", "builder", "opus")
    store.add_run("T-2", "merge", "")
    runs(store, AGENT, CHECK)
    facts = {"running": 2, "max": 2, "windows": windows("ok")}
    out = status.render(*one, True, speed=facts)
    assert out.splitlines()[0] == "koi test  * running   agents #- 1/2 1 merge   needs you 0"
    assert out.count("> running") == 1 and "> merging, no AI" in out
    runs(store, CHECK)
    assert "agents -- 0/2 1 merge" in status.render(*one, True, speed=facts)
    runs(store, AGENT, {**AGENT, "id": "T-2", "ticket": "T-2"})  # newer than the facts: no word beside 2/2
    assert "agents ## 2/2   needs" in status.render(*one, True, speed={**facts, "running": 1})


def test_stopped_runs_nothing(one):
    cfg, store, board = one
    store.set("queue", json.dumps({"running": [{"id": "T-1", "ticket": "T-1", "role": "builder", "ai": True}]}))
    lines = status.render(*one, False).splitlines()
    assert lines[:2] == ["koi test  = stopped   agents -- 0/2   needs you 0", "start it: koi up -d"]
    assert any("T-1" in ln and "= stopped" in ln for ln in lines) and "running" not in "\n".join(lines)


def test_paused_by_you(one):
    runs(one[1], AGENT)
    one[1].set("paused", "1")
    lines = status.render(*one, True, speed=FACTS).splitlines()
    assert lines[0].startswith("koi test  = paused by you   agents #- 1/2") and lines[1] == "go on: koi resume"
    assert "stopped, paused by you" in status.render(*one, False)


def test_paused_for_usage(one):
    until = NOW + dt.timedelta(hours=2)
    one[1].set("paused_until", until.isoformat())
    one[1].set("pause_info", json.dumps({"cause": "session_pace", "numbers": "session 80% used"}))
    out = status.render(*one, True, gate_info=gate(), speed={**FACTS, "windows": windows("stop")})
    assert f"= paused: session pace until {until.astimezone():%a %H:%M}" in out.splitlines()[0]
    assert out.splitlines()[1] == "go on: koi resume --force" and out.count("session pace") == 1


def test_no_usage_reading(one):
    out = status.render(*one, True)
    assert "usage ?" in out and "koi get usage" in out and "%" not in out


def test_an_old_reading_of_a_window_that_ended_is_unknown():
    old = [{**windows()[0], "resets": (NOW - dt.timedelta(hours=1)).isoformat()}]
    assert usage_view.status_rows(old, NOW, False) == [
        ("session", "[--------------------]     ?", "?", "?", "reset unknown")]


def test_api_billing_shows_money(one):
    cfg, store, _ = one
    cfg.billing.mode, cfg.billing.per_day_usd = "api", 10
    store.update_run(store.add_run("T-1", "programmer", "opus"), status="finished", cost_usd=2.5)
    out = status.render(*one, True, speed=FACTS)
    assert "25%  ok  $2.50 of $10.00" in out and "session" not in out and "usage ?" not in out
    cfg.billing.per_day_usd = 0
    assert "stop  $2.50 of $0.00" in status.render(*one, True)


def test_a_project_without_claude_has_no_usage_line(one):
    one[0].tool = "codex"
    for s in one[0].workflow.stages:
        s.tool = None
    assert "usage" not in status.render(*one, True)


def test_several_projects_share_usage_reason_and_machine_alerts(repo, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: 1)
    disk = json.dumps([{"key": "health:disk", "severity": "overdue", "text": "Disk is 91% full (fix: koi cleanup)"}])
    for name in ("one", "two"):
        projects.init_project(repo, name)
        cfg = config_mod.load(name)
        Board.for_config(cfg).create("Same work", status="planned")
        Store(cfg.db_path).set(autoideas.HEALTH_KEY, disk)
    runs(Store(cfg.db_path), AGENT)
    Store(cfg.db_path).set("paused", "1")
    monkeypatch.setattr("koi.commands.daemon._gate_info", gate)
    monkeypatch.setattr("koi.commands.daemon._speed_facts", lambda: FACTS)
    monkeypatch.chdir(tmp_path)
    assert cli.main(["status"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("koi  * running   agents #- 1/2   needs you 0")
    assert out.count("36%") == out.count("91% full") == out.count("paused by you") == 1
    assert "PROJECT one   needs you 0" in out and "PROJECT two  = paused by you" in out
    # one project alone still counts the agents of all, from the same queues
    state = paths.state_json()
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text(json.dumps({"projects": {"one": {}, "two": {}, "gone": {}}}))
    for name in ("one", "two"):
        assert cli.main(["-p", name, "status"]) == 0
        assert "agents #- 1/2" in capsys.readouterr().out.splitlines()[0]


def test_no_tickets(cfg):
    out = status.render(cfg, Store(cfg.db_path), Board.for_config(cfg), True)
    assert 'koi idea "..."' in out and "NOW" not in out


def test_a_deploy_without_a_ticket_runs_now(one):
    one[1].set("queue", json.dumps({"running": [{"id": "deploy-dev", "ticket": None, "role": "deploy"}]}))
    assert re.search(r"NOW +- +deploy-dev +- +> running", status.render(*one, True))


def test_the_tables_and_json_agree_on_what_runs(one, monkeypatch, capsys):
    cfg, store, board = one
    board.create("Second", status="planned")
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: 1)
    monkeypatch.setattr(cli, "_cfg", lambda args: cfg)
    store.add_run("T-2", "tester", "opus")  # not in the snapshot: the queue is the one source for what runs
    store.set("queue", json.dumps({"running": [{"id": "T-1", "ticket": "T-1", "role": "builder", "ai": True}]}))
    assert cli.main(["get", "tickets", "-o", "json"]) == 0
    noted = {t["id"] for t in json.loads(capsys.readouterr().out) if t["note"].startswith("running")}
    assert cli.main(["get", "tickets"]) == 0
    shown = {ln.split()[0] for ln in capsys.readouterr().out.splitlines() if "> running" in ln}
    assert noted == shown == {"T-1"}
    assert "agents #- 1/2" in status.render(cfg, store, board, True)


@pytest.mark.parametrize("kind, message, want", [
    ("run_started", "reviewer run 7 (opus, 30 turns: default)", "reviewer started"),
    ("run_finished", "reviewer run 7: success ($0.40)", "reviewer done"),
    ("run_finished", "tester run 8: no_result ($0.40)", "tester failed"),
    ("run_finished", "builder run 9: max_turns_continue ($0.40)", ""),
    ("done", "T-1 merged into koi/dev", "merged"), ("needs_human", "T-1 needs you: x", "needs you"),
    ("release", "shop released v1.2.0 (koi/dev merged into main): T-1", "released v1.2.0"),
    ("release", "T-1 hotfix released as v1.2.1 on main", "released v1.2.1"),
    ("deploy_ok", "shop: production: c14eff0", "deployed production"),
    ("deploy_failed", "shop: deploy of c14 to production failed: 502", "deploy production failed"),
    ("pause", "Pausing: week 91%. Resuming at x.", "paused"), ("resume", "Resuming after the pause.", "resumed")])
def test_event_words(kind, message, want):
    assert events.words(kind, message) == want


def test_recent_folds_repeats_and_logs_events_keeps_all(sample, capsys):
    store = Store(sample.db_path)
    long = "week 91% used and a very long budget sentence " * 6 + "END"
    for i in range(3):
        store.event("pause", f"Pausing: {i}")
    for _ in range(300):  # internal events never push the others out
        store.event("brain_staged", long, "T-1")
    rows = events.recent(store)
    assert len(rows) == 5 and rows[-1][1:] == ("-", "paused x3")
    assert "brain_staged" not in koi(capsys, "status")
    out = koi(capsys, "logs", "--events", "-n", "1")
    assert "brain_staged" in out and " ".join(long.split()) in " ".join(re.sub(r"\n +", " ", out).split())
    assert koi(capsys, "logs", "--events", "t1", "-n", "400").count("brain_staged") == 300
    with pytest.raises(SystemExit):
        cli.main(["-p", "shop", "logs", "--events", "--list"])


def test_a_failed_deploy_has_its_command(one):
    from koi import needs
    n = needs.Need("deploy", "DEPLOY", "dev", "deploy to dev failed: exit code 3", "koi job run deploy-dev")
    assert status.problems([], [n], []) == "x deploy to dev failed: exit code 3   koi job run deploy-dev"
