"""T-491: the dashboard shows bars and short words; sentences only behind a closed "why"."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from koi import glance, merge_queue, speed
from koi.web import assets
from webpage import page_source

HTML = page_source()
JS = assets.js_bundle().decode()
CSS = assets.css_bundle().decode()


def _fn(name: str) -> str:
    a = JS.index(f"function {name}(")
    return JS[a:JS.index("\n}", a)]


def test_bar_has_a_text_alternative_and_a_visible_number():
    js = _fn("usageBar")
    assert 'role:"img","aria-label":t.label' in js
    words, track = _fn("usageWords"), _fn("usageTrack")
    assert "even pace ${Math.round(w.target)}%" in words and "clampPct(Math.round(w.target))" in track and '" used"' in words
    assert 'class:"upct"' in js and "t.state" in js  # number and word, never colour alone
    assert "@media (max-width:500px)" in CSS and ".utrack" in CSS


def test_speed_panel_why_is_closed_static_markup():
    assert '<details id="speedWhy" class="why"><summary>why</summary>' in HTML  # static: stays open on refresh
    assert HTML.index('id="speedWhy"') < HTML.index('id="speedSet"')
    assert "sp.note" in _fn("fillSpeed") and "$(\"#speedSaid\")" in _fn("fillSpeed")


def test_the_top_bar_has_one_short_button_and_no_usage_bar():
    header = HTML[HTML.index("<header>"):HTML.index("</header>")]
    assert header.count('id="speedPill"') == 1 and "meter" not in header and "ubar" not in header
    assert 'id="boardSpeed"' not in HTML
    body = _fn("renderStatus")
    assert "usage" not in body and "sp.detail" not in body and "sp.text" not in body
    assert "b.title = o.tip;" in body and "Click for" not in JS  # the server words the tooltip
    assert "statusWords(o)" in body and "statusWords(o)" in _fn("fillSpeed")  # the same words at the top of the box
    assert "sp ? sp.note || [] : [o.start]" in _fn("fillSpeed")
    assert "koi up" not in JS.replace("needs koi down, then koi up.", "")  # the server words how to start koi


def test_a_refresh_keeps_the_element_under_a_press():
    assert re.search(r'id="speedPill"[^>]*><span class="stext">', HTML)  # replaced during a press, the click would be lost
    for name in ("renderStatus", "barError"):
        assert 'b.querySelector(".stext").textContent = ' in _fn(name) and "fill(b" not in _fn(name)


def test_the_speed_box_holds_what_left_the_top_bar():
    fill = _fn("fillSpeed")
    for part in ("usageWindows(o)", "o.busy", "o.image.warning", "#speedLegend"):
        assert part in fill, part
    assert "koi stops here" in HTML[HTML.index('id="speedPanel"'):]


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_the_day_is_named_only_when_it_is_not_today():
    core = (assets.JS_DIR / "core.js").read_text()
    line = lambda start: next(x for x in core.splitlines() if x.startswith(start))
    parts = "\n".join([line("function parseTs"), line("const DT_ABS"), line("function fmtTime"), line("const DT_WHEN"),
                        line("function fmtWhen"), line("const DT_TIME"), line("function fmtShort")])
    script = parts.replace("undefined", '"en-GB"') + """
const noon = new Date(); noon.setHours(12,0,0,0);
console.log(JSON.stringify([0,3,30].map(d => fmtShort(new Date(noon.getTime()+d*86400000).toISOString()))));"""
    r = subprocess.run(["node", "-"], input=script, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    today, soon, far = json.loads(r.stdout)
    assert today == "12:00" and re.fullmatch(r"[A-Z][a-z]{2},? 12:00", soon) and re.search(r"\d{4}", far)


def test_redraws_keep_open_parts_and_focus():
    assert "state.healthRows" in _fn("healthRow") and "data-fk" in _fn("healthRow")
    assert "holdFocus(top)" in JS and "holdFocus(box)" in _fn("renderQueue")
    assert "details.why" in _fn("renderQueue")


def test_why_styles_do_not_reach_the_board_cards():
    css = (assets.CSS_DIR / "glance.css").read_text()  # a card's reason line has the class `why` too
    assert "details.why{" in css and not any(line.startswith(".why") for line in css.splitlines())


def test_queue_row_says_once_when_it_starts():
    assert "r.clears_when===first.clears_when" in _fn("renderQueue")


def test_js_words_come_from_the_server():
    assert "r.short || r.word || r.title" in _fn("waitWord")
    assert 'replace(/_/g, " ")' in _fn("waitWord")  # an older snapshot never shows a raw code like usage_slow
    assert speed.speed_info(None, 0, 2, paused=True)["button"] == "Paused by you"
    assert speed.speed_info(None, 2, 2)["button"] == "2 agents working"


def test_merge_line_words_and_alert_lines():
    assert glance.line_word("waiting_merge", ["T-1", "T-2"]) == "T-1 +1"
    assert glance.line_word("waiting_merge") == "merge queue"
    assert glance.line_word("landing") == "landing"
    assert glance.line_word("merging") == "merging"
    page = (Path(__file__).parents[1] / "docs" / "glance.md").read_text(encoding="utf-8")
    for stage in merge_queue.STAGES:  # no stage borrows the background check's word
        assert glance.line_word(stage) != "verifying" and f"| {glance.line_word(stage)} |" in page, stage
    a = glance.alert({"key": "deploy:production", "severity": "error",
                      "text": "Deploy to production failed: health check returned 502 (fix: koi run job deploy)"})
    assert (a["name"], a["fact"]) == ("deploy production", "health check returned 502")
    assert a["text"].endswith("(fix: koi run job deploy)")  # nothing is lost
    long = glance.alert({"key": "health:x", "text": "x: one two three four five six seven eight nine"})
    assert long["fact"] == "one two three four five six seven..."


def test_the_server_words_the_tooltip_and_the_busy_line():
    assert glance.tip(True) == "Click for more info"
    assert glance.tip(False) == f"Click for more info. {glance.START}"
    assert glance.busy(None) == "" and glance.busy(None, True) == "busy: working"
    assert glance.busy("merging T-3", True) == "busy: merging T-3"
