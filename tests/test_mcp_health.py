"""Store of MCP probe results (T-367): transitions, notices, requests, settings."""
import pytest

from koi import fixed_values
from koi import config as config_mod, mcp_health as h, mcp_probe, settings
from koi.store import Store


def res(name="a", status="ok", **kw):
    return mcp_probe.ProbeResult(server=name, status=status, checked_at="2026-01-01T00:00:00+00:00", **kw)


def test_down_and_recovered_once_and_persist(tmp_path):
    db = tmp_path / "s.db"
    s = Store(db)
    assert h.record(s, res()) is None
    assert h.record(s, res(status="down", error_kind="auth")) == "down"
    assert h.record(s, res(status="down", error_kind="auth")) is None
    s2 = Store(db)
    assert [(n, k) for n, k, _ in h.take_notices(s2)] == [("a", "down")]
    assert h.take_notices(s2) == []
    assert h.record(s2, res(status="slow")) == "recovered"
    assert h.record(s2, res()) is None
    assert [k for _, k, _ in h.take_notices(Store(db))] == ["recovered"]


def test_fresh():
    e = res().to_dict()
    from datetime import datetime, timezone
    assert h.fresh(e, 300, datetime(2026, 1, 1, 0, 1, tzinfo=timezone.utc))
    assert not h.fresh(e, 300, datetime(2026, 1, 1, 1, 0, tzinfo=timezone.utc))
    assert not h.fresh(None, 300)


def test_fixed_timing_of_health_checks():
    assert (fixed_values.MCP_HEALTH_INTERVAL_MIN, fixed_values.MCP_HEALTH_CACHE_S,
            fixed_values.MCP_HEALTH_TIMEOUT_S, fixed_values.MCP_HEALTH_SLOW_MS) == (30, 300, 30, 3000)


def test_first_down_gives_no_recovery_notice(tmp_path):
    s = Store(tmp_path / "s.db")
    assert h.record(s, res(status="down", error_kind="auth")) is None
    assert h.record(s, res()) is None
    assert h.record(s, res(status="down", error_kind="auth")) == "down"
    assert h.record(s, res(status="down", error_kind="auth")) is None
    assert [k for _, k, _ in h.take_notices(s)] == ["down"]
    assert h.record(s, res()) == "recovered"
    assert [k for _, k, _ in h.take_notices(s)] == ["recovered"]
    assert h.take_notices(s) == []


def test_untaken_down_and_recovery_cancel_out(tmp_path):
    s = Store(tmp_path / "s.db")
    h.record(s, res())
    assert h.record(s, res(status="down", error_kind="auth")) == "down"
    assert h.record(s, res()) is None
    assert h.take_notices(s) == []
    # The state is clean again: a later failure notifies as usual.
    assert h.record(s, res(status="down", error_kind="auth")) == "down"
    assert [k for _, k, _ in h.take_notices(s)] == ["down"]
