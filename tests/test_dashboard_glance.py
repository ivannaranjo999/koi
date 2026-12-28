"""T-491: the dashboard shows bars and short words; sentences only behind a closed "why"."""

from pathlib import Path

from koi import glance, merge_queue, speed
from koi.web import assets
from koi.web.assets import page_source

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
    assert "sp.detail" in _fn("fillSpeed") and "$(\"#speedSaid\")" in _fn("fillSpeed")


def test_pill_and_board_line_hold_no_sentence():
    for name in ("renderStatus", "renderPauseLine"):
        body = _fn(name)
        assert "timeNodes(sp.text" not in body and "timeNodes(txt" not in body
    assert "o.gate || " not in _fn("renderUsage")  # the gate sentence is not printed in the header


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
    assert speed.speed_info(None, 0, 2, paused=True)["why"] == "by you"
    assert speed.speed_info(None, 2, 2)["why"] == "full speed"


def test_merge_line_words_and_alert_lines():
    assert glance.line_word("waiting_merge", ["T-1", "T-2"]) == "T-1 +1"
    assert glance.line_word("waiting_merge") == "merge queue"
    assert glance.line_word("landing") == "landing"
    assert glance.line_word("merging") == "merging"
    page = (Path(__file__).parents[1] / "docs" / "glance.md").read_text(encoding="utf-8")
    for stage in merge_queue.STAGES:  # no stage borrows the background check's word
        assert glance.line_word(stage) != "verifying" and f"| {glance.line_word(stage)} |" in page, stage
    a = glance.alert({"key": "deploy:production", "severity": "error",
                      "text": "Deploy to production failed: health check returned 502 (fix: koi job run deploy)"})
    assert (a["name"], a["fact"]) == ("deploy production", "health check returned 502")
    assert a["text"].endswith("(fix: koi job run deploy)")  # nothing is lost
    long = glance.alert({"key": "health:x", "text": "x: one two three four five six seven eight nine"})
    assert long["fact"] == "one two three four five six seven..."
