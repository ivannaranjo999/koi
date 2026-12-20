"""Overhead panel API and the weekly Log line (no AI, fake clock)."""

from koi.web.assets import page_source
import datetime as dt
import json

from koi import overhead
from koi.store import Store
from koi.web import server

from test_brain_idle import _setup
from test_supervisor_web import call, home, web, make_repo  # noqa: F401  (fixtures)


def _run(store, ticket, cost, started):
    rid = store.add_run(ticket, "programmer", "sonnet")
    store.update_run(rid, cost_usd=cost, status="finished", started_at=started, ended_at=started,
                     input_tokens=100, cache_read_tokens=300, output_tokens=50, num_turns=3)


def test_api_has_no_summary_without_runs(web, home):
    status, body = call(web + "/api/projects/webby/overhead")
    assert status == 200 and json.loads(body)["summary"] is None


def test_api_summary_with_runs_and_panel_in_page(web, home):
    store = Store(server.load_project("webby").db_path)
    _run(store, "T-001", 1.5, dt.datetime.now(dt.timezone.utc).isoformat())
    d = json.loads(call(web + "/api/projects/webby/overhead")[1])
    s = d["summary"]
    assert (s["tickets"], s["runs"], s["tokens"], s["cost"], s["reread_share"]) == (1, 1, 450, 1.5, 0.75)
    assert "Weekly overhead" not in d["text"] and "Multi-agent overhead" in d["text"]
    html = page_source()
    assert 'id="overheadPanel"' in html and "/overhead`" in html
    assert 'if (state.tab==="runs") loadOverhead(name)' in html  # fetched only on the Runs tab


def test_weekly_line_written_once_per_week(cfg):
    e = _setup(cfg)
    t0 = dt.datetime(2026, 3, 1, 12, tzinfo=dt.timezone.utc)
    _run(e.store, "T-001", 2.0, (t0 - dt.timedelta(days=1)).isoformat())
    log = cfg.dir / "brain" / "Log.md"
    assert e.weekly_overhead(t0) is True
    assert log.read_text().count("Weekly overhead:") == 1
    assert "re-read (cache) share 75%" in log.read_text()
    assert e.weekly_overhead(t0 + dt.timedelta(days=6)) is False
    assert e.weekly_overhead(t0 + dt.timedelta(days=7, minutes=1)) is False  # runs now older than a week: no line
    _run(e.store, "T-002", 1.0, (t0 + dt.timedelta(days=8)).isoformat())
    assert e.weekly_overhead(t0 + dt.timedelta(days=15)) is True
    assert log.read_text().count("Weekly overhead:") == 2


def test_weekly_line_written_on_idle_project_with_same_head(cfg):
    e = _setup(cfg)
    now = dt.datetime.now(dt.timezone.utc)
    _run(e.store, "T-001", 2.0, (now - dt.timedelta(days=1)).isoformat())
    assert e.brain_housekeeping(force=True) is not None  # records HEAD and writes the first weekly line
    log = cfg.dir / "brain" / "Log.md"
    assert log.read_text().count("Weekly overhead:") == 1
    # a week later, no new commit (HEAD unchanged) and housekeeping is due again: the line must still come
    e.store.set("overhead_weekly_at", (now - dt.timedelta(days=8)).isoformat())
    e.store.set("brain_maint_at", (now - dt.timedelta(hours=1)).isoformat())
    assert e.brain_housekeeping() is None  # HEAD unchanged: nothing else to do
    assert log.read_text().count("Weekly overhead:") == 2
    e.store.set("brain_maint_at", (now - dt.timedelta(hours=2)).isoformat())
    e.brain_housekeeping()
    assert log.read_text().count("Weekly overhead:") == 2  # marker is fresh: no duplicate


def test_weekly_line_none_without_runs():
    assert overhead.weekly_line({"stages": [], "split": {}, "overlap": {}}) is None


def test_tick_writes_weekly_line_on_unpaused_idle_project(cfg):
    e = _setup(cfg)
    now = dt.datetime.now(dt.timezone.utc)
    _run(e.store, "T-001", 2.0, (now - dt.timedelta(days=1)).isoformat())
    assert not e.is_paused()
    e.tick()
    log = cfg.dir / "brain" / "Log.md"
    assert log.read_text().count("Weekly overhead:") == 1
    e.tick()
    assert log.read_text().count("Weekly overhead:") == 1
