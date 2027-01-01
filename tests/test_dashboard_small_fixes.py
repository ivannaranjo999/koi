"""T-595: one pair of Pause and Stop, and plain words in the ticket view."""
import datetime as dt
import json
import shutil
import subprocess

import pytest

from koi import reason_words, ticket_times
from koi.web import assets
from koi.web.api_board import run_row
from webpage import page_source

JS = assets.JS_DIR
HTML = page_source()


def node(script):
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def bar(projects, paused=False):
    """The texts of the three stop and pause buttons for this many projects."""
    shell = (JS / "shell.js").read_text()
    fn = shell[shell.index("function renderStopPause"):shell.index("// The one status button")]
    o = {"projects": [{"name": f"p{i}", "paused": paused} for i in range(projects)]}
    return node(f"""const els = {{}}; const $ = s=>els[s] ||= {{}}; const state = {{selected:"p0"}};
{fn}
renderStopPause({json.dumps(o)});
console.log(JSON.stringify([els["#pauseBtn"].textContent, els["#stopall"].textContent, els["#projStop"].hidden,
  els["#projStop"].textContent]));""")


def test_one_project_has_one_pair_of_buttons():
    assert bar(1)[:3] == ["Pause", "Stop", True]
    assert bar(1, paused=True)[0] == "Resume"


def test_several_projects_name_the_reach_of_each_button():
    assert bar(2) == ["Pause project", "Stop all projects", False, "Stop this project"]
    assert bar(2, paused=True)[0] == "Resume project"


def test_nothing_is_lost_and_nothing_is_there_twice():
    assert 'id="projPause"' not in HTML  # it did the same as the top bar's Pause
    for control in ('id="pauseBtn"', 'id="stopall"', 'id="projStop"'):
        assert HTML.count(control) == 1
    assert "/stop`)" in (JS / "main.js").read_text() and '"/api/stop"' in (JS / "shell.js").read_text()


def test_stored_model_reasons_are_read_in_plain_words():
    plain = reason_words.plain
    assert plain("default routing: builder medium/normal → opus (quality_bias quality)") == \
        "usual choice: builder medium ticket, normal risk → opus (set to prefer quality)"
    assert plain("default routing: quality_bias balanced → sonnet") == "usual choice: set to prefer balanced → sonnet"
    assert plain("escalated: a → b after in_progress failed") == "escalated: a → b after in progress failed"
    assert plain(None) is None and plain("") == ""


def test_the_ticket_view_shows_the_stage_name_not_the_stored_key():
    ticket = (JS / "ticket.js").read_text()
    assert '"Status key"' not in ticket and '["Stage",stageLabel(t.column || t.status)]' in ticket
    assert "r.outcome||r.status" in ticket
    assert "Now: ${stageLabel(t.status)}." in (JS / "core.js").read_text()


def test_the_server_sends_run_and_step_outcomes_in_plain_words():
    row = {"id": 1, "ticket_id": "T-1", "role": "reviewer", "model": "haiku", "status": "finished",
           "outcome": "changes_requested", "cost_usd": 0, "num_turns": 1, "model_reason": None, "effort": None,
           "input_tokens": 0, "cache_read_tokens": 0, "output_tokens": 0, "started_at": None, "ended_at": None}
    assert run_row(row)["outcome"] == "changes requested"
    now = dt.datetime.now(dt.timezone.utc)
    assert ticket_times.build([row], [], now).steps[0].outcome == "changes requested"
