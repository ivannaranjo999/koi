import datetime as dt
import json

from koi import digest
from koi.board import Board
from koi.store import Store
from koi.usage import Usage, Window

NOW = dt.datetime(2026, 12, 11, 12, 0, tzinfo=dt.timezone.utc)


def _local(d: dt.datetime) -> str:
    return d.astimezone().strftime("%Y-%m-%d %H:%M")


def setup(cfg):
    return Store(cfg.db_path), Board(cfg.dir / "board")


def test_empty_project(cfg):
    store, board = setup(cfg)
    out = digest.render(digest.build(cfg, store, board, now=NOW))
    assert out.splitlines()[:3] == ["koi test  ● No work   needs you 0", "done 0 · failed 0 · $0.00", "usage unknown"]
    assert not any(x in out for x in ("merged", "unreleased", "resumes", "runs first", "routines", "ideas"))


def test_merged_since_and_truncation(cfg):
    store, board = setup(cfg)
    for i in range(10):
        board.create(f"fresh {i}", status="done", updated=_local(NOW - dt.timedelta(hours=1)))
    board.create("old", status="done", updated=_local(NOW - dt.timedelta(days=3)))
    d = digest.build(cfg, store, board, now=NOW)
    assert len(d.merged) == 10
    out = digest.render(d)
    assert "+2 more" in out and "old" not in out
    assert len(out.splitlines()) <= 25 and len(out) < 3500


def test_since_from_state_mark(cfg):
    store, board = setup(cfg)
    board.create("a", status="done", updated=_local(NOW - dt.timedelta(hours=5)))
    store.set("digest_last", (NOW - dt.timedelta(hours=2)).isoformat())
    assert digest.build(cfg, store, board, now=NOW).merged == []


def test_cost_actions_resume_and_first(cfg):
    store, board = setup(cfg)
    t = board.create("needs", status="review", human_actions=[
        {"id": "A1", "what": "set the key", "status": "open"}, {"id": "A2", "what": "done", "status": "resolved"}])
    board.create("stuck", status="needs_human")
    dep = board.create("dep", status="planned")
    board.create("blocked", status="planned", depends_on=[dep.id], priority=1)
    board.create("urgent", status="planned", priority=1)
    store.set("paused_until", (NOW + dt.timedelta(hours=3)).isoformat())
    d = digest.build(cfg, store, board, now=NOW)
    assert [a["text"] for a in d.needs_you if a["id"] == t.id] == ["set the key"]
    assert any(a["text"] == "needs a decision" for a in d.needs_you)
    assert d.resume_at and "koi resumes" in digest.render(d) and f"! {t.id} A1 set the key" in digest.render(d)
    assert [f["title"] for f in d.first][0] == "urgent" and "blocked" not in [f["title"] for f in d.first]
    store.set("unreleased_tickets", json.dumps(["T-1", "T-2"]))
    assert digest.build(cfg, store, board, now=NOW).unreleased == 2


def test_forecast_math(cfg):
    from koi import pacing
    store, board = setup(cfg)
    u = Usage(weeks=[Window(40, NOW + dt.timedelta(days=5))], subscription=True)  # 2 of 7 days elapsed
    d = digest.build(cfg, store, board, now=NOW, usage=u)
    assert round(d.week_projected) == 140
    assert "week 40% stop · week ~140% by reset, 70% line hits first" in digest.render(d)
    assert pacing.forecast("week", Window(0, NOW), NOW) is None


def test_render_worst_case_line_limit(cfg):
    store, board = setup(cfg)
    for i in range(12):
        board.create(f"fresh {i}", status="done", updated=_local(NOW - dt.timedelta(hours=1)))
    d = digest.build(cfg, store, board, now=NOW)
    d.needs_you = [{"id": f"T-{i}", "text": "x" * 200} for i in range(12)]
    d.first = [{"id": f"T-{i}", "title": "y" * 200} for i in range(12)]
    d.usage_known, d.week_pct, d.week_projected = True, 40.0, 140.0
    out = digest.render(d)
    assert len(out.splitlines()) <= 25
    assert "week 40%" in out and "+9 more: koi get todo" in out
    assert all(len(ln) <= 62 for ln in out.splitlines())


def test_digest_routines_section_only_when_needed(monkeypatch):
    from koi import digest
    d = digest.Digest(project="p", since="2026-01-01T00:00:00+00:00", now="2026-01-02T00:00:00+00:00")
    assert "routines" not in digest.render(d)
    d.routines = [{"name": "sweep", "chip": "overdue"}]
    assert "routines to check 1:\n  sweep: overdue" in digest.render(d)


def test_header_names_the_pause_and_failed_tickets(cfg):
    store, board = setup(cfg)
    t = board.create("broke", status="needs_human", attempts=9)
    board.update(t.id, log="needs human: programmer failed 9 times; last: x")
    store.set("paused", "1")
    out = digest.render(digest.build(cfg, store, board, now=NOW))
    assert out.splitlines()[0].startswith("koi test  ● Paused by you") and "failed 1" in out
    assert "Stopped" not in out
    stopped = digest.render(digest.build(cfg, store, board, now=NOW, alive=False), False)
    assert "* Stopped, Paused by you" in stopped and "●" not in stopped


def test_header_names_the_limit_koi_waits_for_as_status_does(cfg):
    from koi.views import status as status_view

    store, board = setup(cfg)
    gate = {"kind": "slow", "cause": "week_pace", "message": "ahead", "allowed": 1, "max": 2, "running": 0}
    d = digest.build(cfg, store, board, now=NOW, gate_info=gate)
    first = digest.render(d).splitlines()[0]
    assert first.startswith("koi test  ● 0 of 2 agents · week pace") and "working" not in first
    assert first.startswith(status_view.title("test", True, None, status_view.speed_of(cfg, [{}], gate, None, None)))
