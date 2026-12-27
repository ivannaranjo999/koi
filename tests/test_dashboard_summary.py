"""T-564: the Pond's state sentence, the two usage lines and the Released list."""
import json
import shutil
import subprocess

import pytest

from koi import releases_log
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
    base = {"agents": 0, "needs": 0, "running": True, "paused": False, "offline": False}
    cases = [{}, {"agents": 1, "needs": 1}, {"agents": 2, "needs": 3}, {"agents": 2, "paused": True},
             {"paused": True}, {"running": False, "needs": 1}, {"offline": True}, {"agents": None}]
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
    ]


@node
def test_usage_bar_has_no_pace_line_when_the_time_passed_is_unknown():
    glance = (assets.JS_DIR / "glance.js").read_text()
    out = run_js("const el = (tag, attrs, ...kids)=>({tag, cls:attrs.class || '', kids:kids.filter(Boolean)});\n" + glance +
                 "console.log(JSON.stringify([{pct:10, passed:40}, {pct:10, passed:null}].map(w=>"
                 "usageTrack(w, 80, {}).kids.map(k=>k.cls))))")
    assert out == [["", "upassed", "ustop"], ["", "ustop"]]


def test_released_list_keeps_the_newest_five_and_a_tag_only_once(tmp_path):
    store = Store(tmp_path / "koi.db")
    for n in range(7):
        releases_log.note(store, f"v0.{n}.0", f"2026-01-0{n + 1}T10:00:00+00:00")
    releases_log.note(store, "v0.6.0", "2026-01-07T10:00:00+00:00")  # a cut-off release is completed again
    assert [r["tag"] for r in releases_log.recent(store)] == ["v0.6.0", "v0.5.0", "v0.4.0", "v0.3.0", "v0.2.0"]
