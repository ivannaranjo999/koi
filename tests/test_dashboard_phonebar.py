"""The slim top bar on phones (T-295): which controls move to the sheet, and the short reset times."""
import json
import re
import shutil
import subprocess

import pytest

from webpage import page_source
from koi.web import assets

HTML = page_source()
CSS = (assets.CSS_DIR / "phonebar.css").read_text()
JS = (assets.JS_DIR / "barsheet.js").read_text()


def test_rarely_used_controls_move_to_the_sheet_and_board_stays():
    tucked = re.search(r"const TUCKED = \[(.*?)\]", JS).group(1)
    assert re.findall(r'"#(\w+)"', tucked) == ["projWrap", "meters", "pauseBtn", "stopall", "phoneBtn", "kaiBtn", "themeBtn"]
    assert '<dialog id="barSheet"' in HTML and 'aria-controls="barSheet"' in HTML
    for i in ("projWrap", "meters", "pauseBtn", "stopall", "phoneBtn", "kaiBtn", "themeBtn"):
        assert HTML.count(f'id="{i}"') == 1, i  # moved, never copied


def test_the_bar_is_one_row():
    assert "flex-wrap:nowrap" in CSS and "position:static" not in CSS


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_short_reset_times():
    core = (assets.JS_DIR / "core.js").read_text()
    parts = re.search(r"function parseTs.*", core).group(0) + "\n" + core[core.index("const DT_TIME"):core.index("function timeStr")]
    parts = parts.replace("undefined", '"en-GB"')
    script = parts + """
const at = h => new Date(Date.now()+h*3600000);
console.log(JSON.stringify([fmtReset(at(3)), fmtReset(at(72)), fmtReset(at(24*8)), fmtReset(null), fmtReset("x")]));"""
    r = subprocess.run(["node", "-"], input=script, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    near, week, far, none, bad = json.loads(r.stdout)
    assert re.fullmatch(r"\d\d:\d\d", near) and re.fullmatch(r"[A-Z][a-z]{2}", week) and re.fullmatch(r"\d+ [A-Z][a-z]+", far)
    assert none == bad == ""


def test_touch_targets_are_tap_sized_on_phones_and_touch_screens():
    css = assets.bundle_css() if hasattr(assets, "bundle_css") else "".join(
        (assets.STATIC / "css" / name).read_text() for name in ("home.css", "board.css", "components.css", "kai.css", "pond.css", "phonebar.css"))
    for rule in ("a.ntitle{display:flex;align-items:center;min-height:var(--tap)}", ".qrow .id{min-width:var(--tap);min-height:var(--tap)}",
                 "summary{min-height:var(--tap)}", ".kaigrip::after", ".pondtext a{padding-block:4px}"):
        assert rule in css
    assert ".places a{padding:0 4px;font-size:14px}" in css


def test_narrowest_phones_get_a_tighter_bar_so_the_page_does_not_scroll_sideways():
    css = (assets.STATIC / "css" / "phonebar.css").read_text()
    assert "@media (max-width:374px)" in css
