"""T-564: the Pond's state sentence, the two usage lines and the Released list."""
import json
import shutil
import subprocess

import pytest

from koi import glance, releases_log
from koi.store import Store
from koi.web import assets

node = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")


def run_js(code):
    r = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr[-800:]
    return json.loads(r.stdout)


@node
def test_sentence_covers_zero_one_many_paused_stopped_and_no_connection():
    js = (assets.JS_DIR / "sentence.js").read_text()
    base = {"agents": 0, "needs": 0, "running": True, "start": glance.START, "paused": False, "offline": False}
    cases = [{}, {"agents": 1, "needs": 1}, {"agents": 2, "needs": 3}, {"agents": 2, "paused": True},
             {"paused": True}, {"running": False, "needs": 1}, {"offline": True}, {"agents": None}, {"needs": None}]
    out = run_js(js + f"console.log(JSON.stringify({json.dumps(cases)}.map(c=>pondSentence({{...{json.dumps(base)}, ...c}})"
                 '.map(p=>typeof p === "string" ? p : "[" + p.link + "]").join(""))))')
    assert out == [
        "The pond is quiet. Nothing needs you.",
        "One agent is at work. One thing [needs you].",
        "Two agents are at work. Three things [need you].",
        "Two agents are still at work. koi is paused.",
        "koi is paused.",
        "koi is stopped. Start it with koi up -d. One thing [needs you].",
        "No connection to the dashboard. koi is trying again.",
        "",
        "The pond is quiet.",
    ]


@node
def test_sentence_counts_work_without_ai():
    js = (assets.JS_DIR / "sentence.js").read_text()
    base = {"agents": 0, "needs": 0, "running": True, "start": glance.START, "paused": False, "offline": False}
    one, two = ["running merge tests"], ["running merge tests", "running release tests"]
    cases = [{"work": one}, {"work": two}, {"work": one + one}, {"work": two + ["running lint"]}, {"agents": 1, "work": one},
             {"paused": True, "work": one}, {"paused": True, "agents": 2, "work": one},
             {"running": False, "work": one}, {"work": one, "needs": 2}, {"work": []}]
    out = run_js(js + f"console.log(JSON.stringify({json.dumps(cases)}.map(c=>pondSentence({{...{json.dumps(base)}, ...c}})"
                 '.map(p=>typeof p === "string" ? p : "[" + p.link + "]").join(""))))')
    assert out == [
        "koi is running merge tests. Nothing needs you.",
        "koi is running merge tests and running release tests. Nothing needs you.",
        "koi is running merge tests. Nothing needs you.",
        "koi is doing 3 jobs without AI. Nothing needs you.",
        "One agent is at work. koi is also running merge tests. Nothing needs you.",
        "koi is paused, but still running merge tests.",
        "Two agents are still at work. koi is paused and also running merge tests.",
        "koi is stopped. Start it with koi up -d.",
        "koi is running merge tests. Two things [need you].",
        "The pond is quiet. Nothing needs you.",
    ]


@node
def test_usage_bar_has_no_pace_line_when_the_even_pace_is_unknown():
    glance = (assets.JS_DIR / "glance.js").read_text()
    out = run_js("const el = (tag, attrs, ...kids)=>({tag, cls:attrs.class || '', kids:kids.filter(Boolean)});\n" + glance +
                 "console.log(JSON.stringify([{pct:10, target:40}, {pct:10, target:null}].map(w=>"
                 "usageTrack(w, 80, {}).kids.map(k=>k.cls))))")
    assert out == [["", "upassed", "ustop"], ["", "ustop"]]


@node
def test_usage_words_are_one_text_for_every_place():
    glance = (assets.JS_DIR / "glance.js").read_text()
    out = run_js('const fmtShort = t=>t ? "Fri 14:00" : "";\n' + glance +
                 'console.log(JSON.stringify([{name:"week", pct:62.6, target:50.4, state:"slow", resets:"x"},'
                 '{name:"session", pct:null, state:"?"}].map(usageWords)))')
    assert out == [
        {"pct": "63%", "state": "slow", "reset": "resets Fri 14:00",
         "label": "week 63% used, even pace 50%, slow, resets Fri 14:00"},
        {"pct": "?", "state": "", "reset": "reset ?",
         "label": "session usage unknown, even pace unknown, reset time unknown"},
    ]


def test_every_usage_view_takes_its_words_from_the_one_builder():
    for view in ("summary.js", "speed.js"):
        js = (assets.JS_DIR / view).read_text()
        assert "usageWords(" in js or "usageBar(w)" in js, view
        assert "`resets " not in js and '"resets "' not in js and "map(usageBar)" not in js, view


def test_released_list_keeps_the_newest_five_and_a_tag_only_once(tmp_path):
    store = Store(tmp_path / "koi.db")
    for n in range(7):
        releases_log.note(store, f"v0.{n}.0", f"2026-01-0{n + 1}T10:00:00+00:00")
    releases_log.note(store, "v0.6.0", "2026-01-07T10:00:00+00:00")  # a cut-off release is completed again
    assert [r["tag"] for r in releases_log.recent(store)] == ["v0.6.0", "v0.5.0", "v0.4.0", "v0.3.0", "v0.2.0"]


@node
def test_fish_label_and_now_row_word_who_works_the_same():
    pond = (assets.JS_DIR / "pond.js").read_text()
    fn = next(line for line in pond.splitlines() if line.startswith("function pondBrief("))
    out = run_js(fn + 'const a = {ticket:"T-35", role_name:"builder", project:"koi"};'
                 'console.log(JSON.stringify([pondBrief(a), pondBrief(a, true)]))')
    assert out == ["T-35, builder", "T-35, builder, koi"]
    assert "pondBrief(a)" in pond and "pondBrief(a, several)" in (assets.JS_DIR / "summary.js").read_text()
