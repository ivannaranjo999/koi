"""Board on a phone (T-258): one stage at a time with a snap strip and a Stage selector; cards show the stage name and a blocked marker."""

import re

from koi.web import server

CSS = (server.STATIC / "koi.css").read_text()
INDEX = (server.STATIC / "index.html").read_text()


def phone_block(css):
    start = css.index("@media (max-width:700px){\n  .stagebar{display:flex}")
    return css[start:css.index("\n}", start)]


def test_phone_board_shows_one_stage_with_snap_and_selector():
    block = phone_block(CSS)
    assert ".stagebar{display:flex}" in block
    assert ".board{grid-auto-columns:100%;gap:0}" in block
    assert ".col{scroll-snap-stop:always}" in block
    assert ".tk{min-height:56px;padding:12px}" in block
    # the snap strip exists on phones (rule from the phone block above), and the selector is the page's control
    assert re.search(r"\.board\{scroll-snap-type:x mandatory", CSS)
    assert re.search(r"\.col\{scroll-snap-align:start", CSS)
    assert 'id="stageSel"' in INDEX and "fillStageSelect(board);" in INDEX
    assert 'class="stagebar" hidden' in INDEX
    # the Stage selector jumps by scrolling the column into view
    assert 'col.scrollIntoView({behavior: matchMedia("(prefers-reduced-motion: reduce)")' in INDEX


def test_stagebar_is_hidden_on_desktop_and_off_the_board_tab():
    code = re.sub(r"/\*.*?\*/", "", CSS, flags=re.S)
    desktop = code[:code.index("@media (max-width:700px){\n  .stagebar")]
    assert ".stagebar{display:none" in desktop
    assert ".stagebar[hidden]{display:none}" in CSS
    assert 'document.querySelector(".stagebar").hidden = $("#tab-board").hidden;' in INDEX


def test_card_keeps_role_tag_and_blocked_marker():
    assert 'const blocked = !!(t.blocked || t.status==="needs_human");' in INDEX
    assert '"tk"+(blocked?" blk":"")' in INDEX
    assert 'el("span",{class:"stage"}, stageLabel(t.status))' in INDEX
    assert 'blocked ? el("span",{class:"tag blk"}, "blocked") : null' in INDEX
    assert "t.role_tag ? el(\"span\"" in INDEX
    assert ".tk.blk{" in CSS and ".tk .stage{" in CSS


def test_stage_names_come_from_board_columns():
    assert "for (const c of columns) STAGE_NAMES[c.id] = c.title;" in INDEX
    assert "function stageLabel(st){ return STAGE_NAMES[st] || st; }" in INDEX


def test_stage_selector_follows_board_visibility():
    assert 'document.querySelector(".stagebar").hidden = $("#tab-board").hidden;' in INDEX
    assert "const ids = [...board.querySelectorAll(\".col\")].map(c=>c.dataset.st);" in INDEX
