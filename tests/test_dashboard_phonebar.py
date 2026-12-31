"""The slim top bar on phones (T-295): which controls move to the sheet, and the short reset times."""
import re


from webpage import page_source
from koi.web import assets

HTML = page_source()
CSS = (assets.CSS_DIR / "phonebar.css").read_text()
JS = (assets.JS_DIR / "barsheet.js").read_text()


def test_rarely_used_controls_move_to_the_sheet_and_board_stays():
    tucked = re.search(r"const TUCKED = \[(.*?)\]", JS).group(1)
    assert re.findall(r'"#(\w+)"', tucked) == ["projWrap", "pauseBtn", "stopall", "phoneBtn", "kaiBtn", "themeBtn"]
    assert '<dialog id="barSheet"' in HTML and 'aria-controls="barSheet"' in HTML
    for i in ("projWrap", "pauseBtn", "stopall", "phoneBtn", "kaiBtn", "themeBtn"):
        assert HTML.count(f'id="{i}"') == 1, i  # moved, never copied


def test_the_bar_is_one_row():
    assert "flex-wrap:nowrap" in CSS and "position:static" not in CSS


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
