"""Times inside server sentences (T-439): the token, its local form and the host timezone."""

import datetime as dt
import time

import pytest

from koi import times
from koi.views import status

TOKEN = "2026-12-22T20:23+00:00"


@pytest.fixture
def madrid(monkeypatch):
    monkeypatch.setenv("TZ", "Europe/Madrid")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def test_token_is_utc_with_minutes_only():
    assert times.token("2026-12-22T21:23:59.5+01:00") == TOKEN
    assert times.token("2026-12-22T20:23:10") == TOKEN  # naive counts as UTC
    assert times.token(dt.datetime(2026, 12, 22, 20, 23, 5)) == TOKEN
    assert times.token(None) == times.token("") == times.token("soon") == ""


def test_local_and_localize_use_the_process_timezone(madrid):
    assert times.local(TOKEN) == "Tue 21:23"
    assert times.local("never") == ""
    assert times.localize(f"resuming at {TOKEN}.") == "resuming at Tue 21:23."


@pytest.mark.parametrize("text", [
    "no times here", "at 2026-12-22T20:23:00+00:00", "at 2026-12-22T20:23:00.123456+00:00",
    "x2026-12-22T20:23+00:00", "2026-12-22T20:23+00:00x", "2026-12-22T20:23+01:00", "2026-99-99T99:99+00:00",
])
def test_other_text_is_unchanged(text, madrid):
    assert times.localize(text) == text


def _host(tmp_path, link=None, file=None):
    localtime, timezone = tmp_path / "localtime", tmp_path / "timezone"
    if link:
        target = tmp_path / "usr/share/zoneinfo" / link
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"")
        localtime.symlink_to(target)
    if file:
        timezone.write_text(file + "\n")
    return times.host_tz(localtime, timezone)


def test_host_tz_prefers_tz_env(tmp_path, monkeypatch):
    monkeypatch.setenv("TZ", ":America/New_York")
    assert _host(tmp_path, link="Europe/Madrid") == "America/New_York"


@pytest.mark.parametrize("env", ["/etc/localtime", "Not/AZone", ""])
def test_host_tz_reads_the_localtime_link(tmp_path, monkeypatch, env):
    monkeypatch.setenv("TZ", env)
    assert _host(tmp_path, link="Europe/Madrid", file="Asia/Tokyo") == "Europe/Madrid"


def test_host_tz_falls_back_to_etc_timezone(tmp_path, monkeypatch):
    monkeypatch.delenv("TZ", raising=False)
    assert _host(tmp_path, link="Not/AZone", file="Asia/Tokyo") == "Asia/Tokyo"


def test_host_tz_is_none_when_nothing_works(tmp_path, monkeypatch):
    monkeypatch.delenv("TZ", raising=False)
    assert _host(tmp_path) is None
    assert _host(tmp_path, file="garbage") is None


def test_short_names_the_day_only_when_it_is_not_today(madrid):
    now = dt.datetime(2026, 12, 29, 8, 0, tzinfo=dt.timezone.utc)  # a Tuesday
    assert times.short("until 2026-12-29T10:48+00:00", now) == "until 11:48"
    assert times.short("until 2026-12-30T10:48+00:00", now) == "until Wed 11:48"
    assert times.short("until 2027-01-04T10:48+00:00", now) == "until Mon 11:48"  # six days ahead
    assert times.short("until 2027-01-08T10:48+00:00", now) == "until 08 Jan 11:48"
    assert times.short("until 2026-12-29T23:30+00:00", now) == "until Wed 00:30"  # the local day, not the UTC one


def test_a_paused_status_line_names_the_day_of_a_later_end(madrid):
    later = dt.datetime.now().astimezone() + dt.timedelta(days=2)
    line = status.pause_word({"by": "week_pace", "until": times.token(later)})
    assert line.endswith(f"until {later:%a %H:%M} · week pace")
