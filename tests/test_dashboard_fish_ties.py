"""T-595: which label belongs to which fish, one pair of Pause and Stop, and plain words in the ticket view."""
import json
import shutil
import subprocess

import pytest

from koi import reason_words
from koi.web import assets
from webpage import page_source

JS = assets.JS_DIR
HTML = page_source()


def node(script):
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def ties(boxes_and_fish):
    source = (JS / "pondlabels.js").read_text()
    return node(f"{source}\nconsole.log(JSON.stringify({json.dumps(boxes_and_fish)}.map(([b, f])=>labelTie(b, f))));")


def test_a_label_at_its_fish_has_no_line_and_a_distant_one_is_tied_from_its_edge():
    box = {"x0": 100, "y0": 100, "x1": 260, "y1": 144}
    near, above, beside = ties([[box, [180, 80]], [box, [180, 20]], [box, [360, 120]]])
    assert near is None
    assert (above["x"], above["y"], above["length"]) == (180, 100, 80) and round(above["angle"], 3) == -1.571
    assert (beside["x"], beside["y"], beside["length"], beside["angle"]) == (260, 120, 100, 0)


def test_the_tie_is_drawn_only_with_several_fish_and_lies_under_the_labels():
    loop = (JS / "pondloop.js").read_text()
    assert "pondMarks.size > 1" in loop and 'class:"pondtie", "aria-hidden":"true"' in loop
    css = (assets.CSS_DIR / "pond.css").read_text()
    assert ".pondtie[hidden]{display:none}" in css and ".fishtag{position:absolute;z-index:1" in css


def bar(projects, paused=False):
    """The texts of the three stop and pause buttons for this many projects."""
    shell = (JS / "shell.js").read_text()
    fn = shell[shell.index("function renderStopPause"):shell.index("// The pill:")]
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
    assert '"Status key"' not in ticket and '["Stage",stageLabel(t.status)]' in ticket
    assert "plainCode(r.outcome||r.status)" in ticket
