"""Board on a phone (T-258): one stage at a time with a snap strip and a Stage selector; cards show the stage name and a blocked marker."""

from koi.web import assets
from koi.web.assets import page_source
import re

from koi.web import server

CSS = assets.css_bundle().decode()
INDEX = page_source()


def phone_block(css):
    start = css.index("@media (max-width:700px){\n  .stagebar{display:flex}")
    return css[start:css.index("\n}", start)]


def test_phone_board_shows_one_stage_with_snap_and_selector():
    block = phone_block(CSS)
    assert ".stagebar{display:flex}" in block
    assert ".board{grid-auto-columns:100%;gap:0}" in block
    assert ".col{scroll-snap-stop:always}" in block
    assert ".tk{position:relative;min-height:56px;padding:10px 12px;display:flex;flex-wrap:wrap" in block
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
    assert 'document.querySelector(".stagebar").hidden = (tab!=="board");' in INDEX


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
    assert 'document.querySelector(".stagebar").hidden = (tab!=="board");' in INDEX
    assert "const ids = [...board.querySelectorAll(\".col\")].map(c=>c.dataset.st);" in INDEX


def _open_ticket():
    return INDEX[INDEX.index("// ---- Ticket view"):INDEX.index("// --- questions.js ---")]


def _function(name):
    return re.search(rf"function {name}\(.*?\n}}\n", INDEX, re.S).group(0)


def test_view_order_and_everything_else_in_details():
    view = _function("openTicket")
    order = ["whereSentence(t", "shortAbout(body)", 'sec("What it needs from you"', 'sec("Proof"', 'sec("Actions"', 'fold);']
    order.sort(key=view.index)
    assert order == ['whereSentence(t', "shortAbout(body)", 'sec("What it needs from you"', 'sec("Proof"', 'sec("Actions"', 'fold);']
    for hidden in ("t.runs", "t.handoffs", "t.cost", "t.decisions", "t.branch", "openRun", "money("):
        assert hidden not in view
    details = _function("ticketDetails")
    titles = ['"Full text"', '"Status"', '"Decisions"', '"Runs"', "`Handoffs", '"Cost"', '"Code"', '"Ticket header"']
    pos = [details.index(f"sec({t}") for t in titles]
    assert pos == sorted(pos)
    for kept in ("t.split_summary", "t.shares_with", "t.warnings", "t.resolutions", "t.pr", "model_reason"):
        assert kept in details
    assert 'class:"scrollx"' in details
    # Details is built when opened, not before
    assert "ontoggle" in view and "fold.open" in view


def test_actions_keep_every_verb_and_mark_done_asks_first():
    actions = _function("ticketActions")
    for verb in ('"retry"', '"pause"', '"resume"', '"done"', '"priority"', '"kind"'):
        assert f"run({verb}" in actions
    assert 'confirm("Mark this ticket done?")' in actions
    assert "blockedAnswer" in _function("ticketNeed")


def test_sheet_is_one_component_with_focus_return_and_trap():
    assert INDEX.count('classList.add("open")') == 1
    assert 'class="drawer sheet"' in INDEX and 'class="sheetprog"' in INDEX
    for name in ("openTicket", "openRun"):
        m = re.search(rf"function {name}\(.*?\n}}\n", INDEX, re.S)
        assert "openSheet(" in m.group(0)
    assert "sheetOpener = document.activeElement" in INDEX
    assert "sheetOpener.focus()" in INDEX
    assert 'e.key!=="Tab"' in INDEX and "e.shiftKey" in INDEX
    assert 'e.key==="Escape"' in INDEX


def test_sheet_progress_is_css_only_and_reduced_motion_safe():
    assert "scroll-timeline:--sheet" in CSS and "timeline-scope:--sheet" in CSS
    block = CSS[CSS.index("@media (prefers-reduced-motion:no-preference)"):]
    block = block[:block.index("\n@media", 10)] if "\n@media" in block[10:] else block
    assert ".sheetprog{animation:koi-progress linear both;animation-timeline:--sheet}" in block
    static = re.search(r"\.sheetprog\{position:absolute[^}]*\}", CSS).group(0)
    assert "scaleX(0)" in static and "animation" not in static
    assert 'addEventListener("scroll"' not in INDEX
    assert "@media (max-width:700px){\n  .drawer.sheet{width:100%;height:100dvh}" in CSS


def test_long_title_word_keeps_close_button_on_screen():
    # T-316: a flex item keeps its longest word's width unless min-width is 0, which pushed Close off a phone screen.
    assert ".drawer .hd strong{min-width:0;overflow-wrap:anywhere}" in CSS and ".drawer .hd button{flex:none}" in CSS


def test_front_matter_moves_to_details_fold():
    assert "splitFront(t.text)" in _open_ticket()
    assert "function splitFront" in INDEX
    assert "front" not in _function("openTicket")
    assert "cleanTicketText(front)" in _function("ticketDetails")


def test_sheet_note_field_keeps_its_width_on_phones():
    # the retry note shares a wrapping row with buttons; it must not shrink to a sliver
    assert ".sheet .row input{flex:1 1 180px;min-width:0}" in CSS


def test_card_leads_with_title_then_why_it_waits_then_the_small_facts():
    card = INDEX[INDEX.index("function boardCard"):INDEX.index("const PRIORITIES")]
    assert card.index('el("div",{class:"t"}') < card.index('class:"why"') < card.index('class:"idline"') < card.index('class:"tags"')
    # T-272: work without AI and the reason to wait are tags beside the agent's; the merge stage only without them
    assert card.index("t.role_tag ?") < card.index("workTag(t.work)") < card.index("t.wait.label")
    assert "t.merge_stage && !t.work && !t.wait" in card
    assert "workTag(e)" in _function("renderQueue") and "workText(t.work)" in _function("whereSentence")
    assert "t.wait.why" in _function("whereSentence")  # paced: not just "when an agent is free"


def test_board_place_styles_live_in_board_css():
    board = (assets.CSS_DIR / "board.css").read_text()
    for name in ("views.css", "components.css"):
        other = (assets.CSS_DIR / name).read_text()
        assert not re.search(r"^\.(tk|col|dg|qrow|qsec|qstrip|qstage|qnow)\b", other, re.M), name
    assert "board.css" in assets.CSS_PARTS
    # graph, strip and queue sections wrap instead of scrolling sideways
    assert ".dg{display:grid;grid-template-columns:repeat(auto-fit," in board
    assert ".qsecs{display:grid;grid-template-columns:repeat(auto-fit," in board
    assert "#tab-deps,#tab-queue{flex:1;min-height:0;overflow-y:auto;overflow-x:hidden" in board


def test_a_closed_done_column_keeps_its_button_at_the_top():
    # an empty card area that grows would push "Show latest 12" below the fold on a long board
    assert 'col.classList.add("collapsed")' in assets.js_bundle().decode()
    assert ".col.collapsed .cards{display:none}" in CSS
