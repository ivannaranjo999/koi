"""Engine + issue mirror (T-224): off changes nothing, mirror follows the lifecycle, failures stay contained."""
import itertools

from koi.config import IssuesConfig, load
from koi.issues.mirror import Mirror
from test_engine import happy_agent, make_engine, run_until_quiet
from test_issue_mirror import FakeProvider


def _engine(cfg, mode, provider):
    cfg.issues.mode = mode
    e = make_engine(cfg, happy_agent)
    e.issue_provider = provider
    if mode == "mirror":
        c = itertools.count(0, 100)
        e.mirror = Mirror(e.store, provider, "koi", clock=lambda: float(next(c)))
    return e


def _finish(e):
    e.mirror.flush(e.board.tickets(), wait=True)


def test_off_makes_no_calls_and_no_rows(cfg):
    p = FakeProvider()
    e = _engine(cfg, "off", p)
    e.board.create("Add feature")
    run_until_quiet(e)
    assert p.calls == [] and e.store.issue_map_all() == [] and e.mirror is None


def test_mirror_lifecycle_create_update_close(cfg):
    p = FakeProvider()
    e = _engine(cfg, "mirror", p)
    t = e.board.create("Add feature")
    run_until_quiet(e)
    _finish(e)
    kinds = [c[0] for c in p.calls]
    assert kinds[0] == "create" and "update" in kinds
    assert e.board.get(t.id).status in ("ready_to_merge", "done", "merged")
    e.board.update(t.id, status="done", log="merged")
    _finish(e)
    assert p.issues[1]["closed"] is True


def test_events_filter(cfg):
    p = FakeProvider()
    cfg.issues.events = ["released"]
    e = _engine(cfg, "mirror", p)
    e.board.create("Add feature")
    e._mirror_flush()
    _finish(e)
    assert p.calls == []


def test_raising_provider_never_changes_status(cfg):
    p = FakeProvider()
    p.fail = [RuntimeError("boom")] * 50
    e = _engine(cfg, "mirror", p)
    t = e.board.create("Add feature")
    run_until_quiet(e)
    _finish(e)
    assert e.board.get(t.id).status != "backlog"


def test_observer_exception_does_not_break_board(cfg):
    e = _engine(cfg, "mirror", FakeProvider())
    e._mirror_notify = lambda *a, **k: 1 / 0
    t = e.board.create("x")
    e.board.update(t.id, status="planned")
    assert e.board.get(t.id).status == "planned"


def test_no_token_stays_off_with_one_event(cfg, monkeypatch):
    for k in ("GITHUB_TOKEN", "GITEA_TOKEN", "GITLAB_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    cfg.issues.mode = "mirror"
    e = make_engine(cfg, happy_agent)
    e.board.create("a")
    e._mirror_flush()
    e._mirror_flush()
    evs = [x for x in e.store.events(50) if x["kind"] == "issues"]
    assert len(evs) == 1 and "no token/provider" in evs[0]["message"] and e.mirror is None


def test_config_defaults_and_validation(cfg, tmp_path):
    assert IssuesConfig().mode == "off" and "needs_human" in IssuesConfig().events
    import pytest
    from koi.config import _build_issues
    with pytest.raises(ValueError):
        _build_issues({"mode": "sync"})
    with pytest.raises(ValueError):
        _build_issues({"events": ["nope"]})
