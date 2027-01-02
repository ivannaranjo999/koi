"""T-686: `koi get usage` says why koi is paused or slowed and when it starts again, and what changes that."""
import datetime as dt

import pytest

from koi import cli, textfmt, usage
from koi.commands import daemon
from koi.views import usage as usage_view

NOW = dt.datetime.now(dt.timezone.utc)
RESET = NOW + dt.timedelta(days=5)


@pytest.fixture
def reading(monkeypatch, tmp_path):
    def set_week(pct: float) -> None:
        u = usage.Usage(weeks=[usage.Window(pct, RESET)], subscription=True)
        monkeypatch.setattr(usage, "fetch", lambda *a, **k: u)

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(textfmt, "width", lambda: 80)
    set_week(5.0)
    return set_week


def run(capsys, monkeypatch, gate=None, facts=None) -> str:
    monkeypatch.setattr(daemon, "_gate_info", lambda: gate)
    monkeypatch.setattr(daemon, "_speed_facts", lambda: facts)
    assert cli.main(["get", "usage"]) == 0
    return capsys.readouterr().out


def test_paused_shows_the_reason_and_when_koi_starts_again(reading, capsys, monkeypatch):
    reading(95.0)  # over the stop line
    until = (NOW + dt.timedelta(hours=2)).isoformat()
    pause = {"by": "usage_pause", "cause": "usage_pause", "until": until, "window": "week", "line": 90}
    out = run(capsys, monkeypatch, facts={"running": 0, "max": 2, "pause": pause})
    assert out.startswith("Paused until ") and out.count("Paused") == 1
    assert "STARTS AGAIN" in out and max(map(textfmt.columns, out.splitlines())) <= 80
    assert "billing.reserve_for_me" in out and "billing.pace" in out


def test_slowed_shows_one_line_with_the_reason(reading, capsys, monkeypatch):
    gate = {"message": "m", "kind": "week_pace", "cause": "week_pace", "allowed": 1, "max": 2}
    out = run(capsys, monkeypatch, gate, {"running": 1, "max": 2})
    assert out.splitlines()[0].startswith("1 of 2 agents") and "week pace" in out.splitlines()[0]
    assert "KOI STARTS AGAIN" not in out


@pytest.mark.parametrize("facts", [None, {"running": 2, "max": 2}, {"running": 0, "max": 2}])
def test_not_paused_shows_neither(reading, capsys, monkeypatch, facts):
    out = run(capsys, monkeypatch, facts=facts)
    assert out.split()[0] == "USED" and "Paused" not in out and "STARTS AGAIN" not in out
    assert "setting  billing.reserve_for_me (" in out


def test_without_a_reading_the_reason_and_settings_stay():
    out = usage_view.render(None, above="Paused by you", below="setting  billing.pace (even)")
    assert out.startswith("Paused by you\n\nCould not read") and out.endswith("billing.pace (even)")
