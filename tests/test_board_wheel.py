"""T-125: a sideways swipe scrolls the board also with the pointer over a column (real wheel events in Chromium)."""

import re
import shutil

import pytest

from koi.web import assets

BOARD_JS = (assets.CSS_DIR.parent / "js" / "board.js").read_text()


def test_a_column_contains_only_vertical_scrolling():
    css = (assets.CSS_DIR / "board.css").read_text()
    cards = re.search(r"^\.cards\{[^}]*\}", css, re.M).group()
    assert "overflow-y:auto;overflow-x:hidden" in cards and "overscroll-behavior:auto contain" in cards


def _page() -> str:
    handler = BOARD_JS[BOARD_JS.index("function boardWheel"):BOARD_JS.index("// One health alert")]
    column = '<div class="col"><h3>x</h3><div class="cards">' + '<div class="tk">card</div>' * 40 + "</div></div>"
    return (f"<!doctype html><style>{assets.css_bundle().decode()}</style>"
            f'<div style="height:400px;display:flex"><div id="tab-board" class="board">{column * 12}</div></div>'
            f"<script>const $ = s=>document.querySelector(s);{handler}</script>")


@pytest.fixture(scope="module")
def chromium():
    exe = shutil.which("chromium")
    if not exe:
        pytest.skip("chromium not installed")
    api = pytest.importorskip("playwright.sync_api")
    with api.sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=exe, args=["--no-sandbox"])
        yield browser
        browser.close()


@pytest.mark.parametrize("name,dx,dy,shift,start,moves", [
    ("sideways", 120, 0, False, 0, "board"),
    ("slanted", 120, 20, False, 0, "board"),
    ("slanted back", -120, 20, False, 300, "board"),
    ("shift+wheel", 0, 120, True, 0, "board"),
    ("vertical", 0, 120, False, 0, "column"),
    ("mostly vertical", 20, 120, False, 0, "column"),
])
def test_wheel_over_a_column(chromium, name, dx, dy, shift, start, moves):
    page = chromium.new_page(viewport={"width": 900, "height": 500})
    try:
        page.set_content(_page())
        page.evaluate("x => { document.querySelector('.board').scrollLeft = x; }", start)
        x = page.evaluate("""() => [...document.querySelectorAll('.cards')].map(c => c.getBoundingClientRect())
            .map(r => (r.left + r.right) / 2).find(x => x > 300 && x < 800)""")
        page.mouse.move(x, 200)  # over a card, not over the space between two columns
        assert page.evaluate("x => !!document.elementFromPoint(x, 200).closest('.cards')", x)
        if shift:
            page.keyboard.down("Shift")
        page.mouse.wheel(dx, dy)
        page.wait_for_function(
            "x => document.querySelector('.board').scrollLeft !== x"
            " || [...document.querySelectorAll('.cards')].some(c => c.scrollTop)", arg=start, timeout=5000)
        page.wait_for_timeout(200)  # let a smooth scroll end, so a second scroller would show
        left = page.evaluate("document.querySelector('.board').scrollLeft") - start
        top = page.evaluate("Math.max(...[...document.querySelectorAll('.cards')].map(c => c.scrollTop))")
        assert (left, top) == ((dx or dy, 0) if moves == "board" else (0, dy)), name
    finally:
        page.close()
