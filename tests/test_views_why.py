"""T-488: `koi describe` starts with the whole reason and the setting that changes it."""
import datetime as dt
import json

import pytest

from koi import cli, limit_reasons, paths, queue
from koi.speed import gate_info_of
from koi.budget import Gate
from koi.views import why
from test_views_ticket_card import hold, proj, works  # noqa: F401  (fixture)


@pytest.fixture
def say(proj, capsys):  # noqa: F811
    def run(*argv, code=0):
        assert cli.main(["why" if argv == ("usage",) else "describe", *argv]) == code
        return capsys.readouterr().out
    return run


def supervisor(**extra):
    window = {"name": "session", "pct": 36, "passed": 19, "target": 13, "ahead": 23, "full": 5, "slow": 30, "state": "slow", "resets": None}
    gi = {**gate_info_of(Gate(1, "r", dt.datetime(2026, 12, 24, 15, tzinfo=dt.timezone.utc), "session_pace", "Slowed: x",
                              "billing.pace", numbers="session 36% used, even pace 13% (19% of the window passed), 23 ahead"), 2, 1),
          "windows": [window]}
    paths.state_json().parent.mkdir(parents=True, exist_ok=True)
    paths.state_json().write_text(json.dumps({"supervisor": {"running": True}, "gate_info": gi,
                                              "speed": {"running": 1, "max": 2}, **extra}))


def test_held_by_usage(proj, say):  # noqa: F811
    t = proj[1].create("x", "", status="planned")
    supervisor()
    hold(proj[2], t.id, "usage_slow", "Slowed to 1 of 2 agents: " + "long numbers " * 20 + "END", "when an agent finishes")
    out = say(t.id)
    assert out.startswith(f"{t.id}  . usage\n") and "[###|####" in out and "+23" in out
    assert "END." in out and "Ends when an agent finishes." in out and "setting  billing.pace (even)" in out
    assert max(map(len, out.splitlines())) <= 120


def test_held_by_a_ticket_and_by_same_files(proj, say):  # noqa: F811
    a, b = proj[1].create("a", "", status="review"), proj[1].create("b", "", status="planned")
    hold(proj[2], b.id, "depends_on", f"waits for {a.id}", f"when {a.id} is done", deps=[a.id])
    out = say(b.id)
    assert f"Waits for {a.id}.\nEnds when {a.id} is done." in out and "setting  none changes this" in out
    hold(proj[2], b.id, "same_files", f"touches app.py like {a.id}", holders=[a.id])
    out = say(b.id)
    assert f"Touches app.py like {a.id}." in out and "setting  limits.max_same_file (" in out
    assert "change   koi config set limits.max_same_file VALUE" in out


def test_held_by_a_person_shows_the_whole_question(proj, say):  # noqa: F811
    t = proj[1].create("x", "", status="needs_human")
    question = "Which server " * 30 + "END?"
    proj[1].update(t.id, log=f"needs human: planner has questions: {question}")
    out = say(t.id)
    assert "END?" in out and f'do       koi retry {t.id} --note "your answer"' in out and "setting  none" in out
    proj[1].update(t.id, log="needs human: ticket budget of $5.00 used up")
    assert "setting  billing.per_ticket_usd (" in say(t.id)


def test_global_reason_is_the_full_sentence(proj, say):  # noqa: F811
    t = proj[1].create("x", "", status="planned")
    limit = queue.Reason("docker_gate", "short", clears_when="when Docker answers again").to_dict()
    proj[2].set("queue", json.dumps({"now": {"limit": {**limit, "detail": "Docker is not working: no run can start"}}}))
    out = say(t.id)
    assert "no docker" in out and "Docker is not working: no run can start." in out
    r = {"code": "no_slot", "text": "busy", "tickets": []}
    proj[2].set("queue", json.dumps({"now": {"limit": r}}))  # holds some tickets, not all
    assert "no reason yet" in say(t.id)


def test_other_states_and_no_snapshot(proj, say, monkeypatch):  # noqa: F811
    for status in ("backlog", "planned", "review", "done", "dropped", "split", "paused"):
        t = proj[1].create("x", "", status=status)
        out = say(t.id)
        assert out.startswith(t.id) and "No decisions recorded" in out
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    t = proj[1].create("x", "", status="planned")
    hold(proj[2], t.id, "role_limit", **limit_reasons.reason("role_limit", 1, 1, "tester")["data"])
    out = say(t.id)
    assert "koi is stopped" in out and "what koi saw last" in out and "roles.tester.max_parallel" in out
    works(proj[2], t.id, "tester")
    out = say(t.id)
    assert "This run goes on" in out
    same = "koi is stopped, so no agent starts (start it: koi up -d)."
    assert same in out and same in say("usage")  # one sentence for one state
    say("T-999", code=1)


def test_why_usage(proj, say, monkeypatch):  # noqa: F811
    assert len(say("usage").splitlines()) == 1  # koi runs but has saved nothing yet
    supervisor()
    out = say("usage")
    assert out.startswith("agents #- 1/2  session pace") and "session 36% used, even pace 13% (19% of the window passed), 23 ahead" in out
    assert "billing.pace (even)" in out and "billing.max_parallel (" in out and "[###|####" in out
    monkeypatch.setattr(cli, "_pid_alive", lambda cfg=None: None)
    out = say("usage")
    assert out.startswith("koi is stopped") and len(out.splitlines()) == 1


def test_why_usage_needs_no_project(proj, say, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "_cfg", lambda args: (_ for _ in ()).throw(SystemExit("which project?")))
    supervisor()
    assert "session pace" in say("usage")


def test_control_characters_never_reach_the_terminal():
    assert "\x1b" not in why._wrap("a \x1b[31mred\nline")
