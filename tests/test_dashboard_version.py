"""T-650: an open dashboard tab moves to the new version after koi updates, and never loses text or loops.

The whole dashboard script runs in node on the small DOM of `dashboard_dom.js`. One run is one page load; what the
tab keeps over a reload (sessionStorage and the address) goes from one run into the next.
"""
import json
import re
import shutil
import subprocess

import pytest

from koi.web import assets
from test_dashboard_parity import HERE, Tree

DRIVE = """
api = async path=>{
  if (path==="/api/overview"){ if (!answer) throw new Error("Failed to fetch"); return answer; }
  if (path.endsWith("/tickets/T-1")) return {id:"T-1", title:"A ticket", status:"planned", text:"Words.", runs:[], handoffs:[], open_parts:[]};
  return {};
};
let answer = null, drawn = 0;
loadLan = loadNeeds = loadQueue = loadPond = renderProject = async ()=>{};
renderBar = ()=>{ drawn++; }; renderSummary = renderHome = ()=>{};
const says = v=>{ answer = v===null ? null : {version:v, projects:[{name:"p"}, {name:"q"}]}; return refresh(); };
const notice = ()=>$("#updated").textContent;
const button = ()=>$("#updated").querySelector("button");
"""


@pytest.fixture
def load(tmp_path):
    if shutil.which("node") is None:
        pytest.skip("node not installed")
    page = next(k for k in Tree((assets.STATIC / "index.html").read_text()).open[0]["kids"] if isinstance(k, dict) and k["tag"] == "html")

    def run(steps, page_version="1", tab=None):
        """Load the page served by `page_version` in a tab, do `steps`, return what they put in `out` and the tab."""
        tab = tab or {"session": {}, "hash": ""}
        script = tmp_path / "page.js"
        script.write_text("\n".join([
            f"const PAGE = {json.dumps(page).replace('__KOI_VERSION__', page_version)};", (HERE / "dashboard_dom.js").read_text(),
            f"Object.assign(session, {json.dumps(tab['session'])}); location.hash = {json.dumps(tab['hash'])};",
            assets.js_bundle().decode(), DRIVE, "(async ()=>{ const out = {};", steps,
            "out.reloads = reloads; out.notice = notice(); out.tab = {session, hash:location.hash};",
            "console.log(JSON.stringify(out)); process.exit(0); })().catch(e=>{ console.error(e); process.exit(1); });"]))
        r = subprocess.run(["node", str(script)], capture_output=True, text=True, timeout=60)
        assert r.returncode == 0 and r.stdout, r.stderr[-1500:]
        return json.loads(r.stdout.splitlines()[-1])
    return run


def test_the_same_version_does_nothing(load):
    out = load('await says("1"); await says("1"); out.drawn = drawn;')
    assert (out["reloads"], out["notice"], out["drawn"]) == (0, "", 2)


def test_an_idle_page_reloads_once_and_comes_back_to_the_same_place(load):
    out = load("""location.hash = "#/board/queue"; await says("1"); state.selected = "q"; await openTicket("q", "T-1");
      document.querySelector("#dBody details.details").open = true; $("#drawer .bd").scrollTop = 40;
      await says("2"); await says("2"); out.drawn = drawn;""")
    assert (out["reloads"], out["notice"], out["drawn"]) == (1, "", 1)  # nothing is drawn while the page leaves
    back = load("""out.first = state.selected; await says("2"); out.drawer = state.drawer; out.open = $("#drawer").classList.contains("open");
      out.details = document.querySelector("#dBody details.details").open; out.scroll = $("#drawer .bd").scrollTop;
      closeDrawer(); await says("2"); out.again = state.drawer;""", "2", out["tab"])
    assert back["first"] == "q" and back["tab"]["hash"] == "#/board/queue"
    assert back["open"] and back["drawer"] == {"project": "q", "id": "T-1"} and back["details"] and back["scroll"] == 40
    assert (back["reloads"], back["notice"], back["again"]) == (0, "", None)


def test_typed_text_keeps_the_page_and_shows_the_notice(load):
    out = load("""await says("1"); $("#ideaText").value = "my idea"; await says("2"); const b = button(); await says("2");
      out.text = $("#ideaText").value; out.same = b===button(); out.notice1 = notice(); out.reloads1 = reloads;
      $("#ideaText").value = ""; await says("2");""")
    assert out["text"] == "my idea" and out["same"]  # drawn once: the button keeps the keyboard
    assert out["reloads1"] == 0 and out["notice1"] == "koi was updatedReload"
    assert out["reloads"] == 1  # sent: nothing to lose any more


@pytest.mark.parametrize("busy", [
    'await openTicket("p", "T-1"); $("#dropReason").value = "not needed";',
    '$("#speedPanel").setAttribute("open", "");',
    "kai.open = true;",
    'openSheet("Run 7");',
    "state.newProject = true;",
    'homeNote("The project was not created");',
    '$("#ideaText").focus();',
])
def test_what_a_reload_would_interrupt_shows_the_notice(load, busy):
    out = load(f'await says("1"); {busy} await says("2");')
    assert out["reloads"] == 0 and out["notice"]


def test_things_that_are_not_typed_text(load):
    out = load("""await says("1"); await openTicket("p", "T-1"); $("#dropReason").value = "gone with the view"; closeDrawer();
      renderToolPicks({ai_tools:{choices:["claude"], default:"claude", detected:null, local:{model:"m", base_url:"http://localhost:1"}}});
      out.url = toolPicks.newTool.url.value; $("#ideaText").focus(); document.focused = false; await says("2");""")
    assert out["url"] == "http://localhost:1" and out["reloads"] == 1


def test_no_reload_right_after_a_click(load):
    out = load("""await says("1"); fire(document.body, "pointerdown"); await says("2"); out.first = reloads; out.said = notice();
      lastInput -= 11000; await says("2");""")
    assert (out["first"], out["said"], out["reloads"]) == (0, "", 1)


def test_a_page_that_is_still_old_after_the_reload_does_not_loop(load):
    tab = load('await says("1"); await says("2");')["tab"]
    for _ in range(2):
        out = load('await says("2"); await says("2");', "1", tab)
        assert out["reloads"] == 0 and out["notice"]
        tab = out["tab"]
    assert load('await says("3");', "1", tab)["reloads"] == 1  # the next version gets its own try


def test_two_servers_in_turn_do_not_loop(load):
    tab, count = None, 0
    for i in range(6):
        out = load(f'await says("{2 - i % 2}");', str(1 + i % 2), tab)
        tab, count = out["tab"], count + out["reloads"]
    assert count == 2


def test_without_storage_only_the_button_reloads(load):
    out = load("""sessionStorage.getItem = sessionStorage.setItem = ()=>{ throw new Error("blocked"); };
      await says("2"); out.first = reloads; out.said = notice(); fire(button(), "click");""")
    assert out["first"] == 0 and out["said"] and out["reloads"] == 1


def test_the_button_asks_before_typed_text_is_lost(load):
    out = load("""let asked = 0; ask = ()=>{ asked++; return false; };
      $("#ideaText").value = "my idea"; await says("2"); fire(button(), "click"); out.kept = reloads; out.asked = asked;
      ask = ()=>true; fire(button(), "click");""")
    assert (out["kept"], out["asked"], out["reloads"]) == (0, 1, 1)


def test_koi_unreachable_or_without_a_version_does_nothing(load):
    out = load('await says("1"); await says(null); await says(undefined); await says("");')
    assert out["reloads"] == 0 and out["notice"] == ""


def test_the_notice_goes_when_the_versions_match_again(load):
    out = load('$("#ideaText").value = "x"; await says("2"); out.said = notice(); await says("1");')
    assert out["said"] and out["notice"] == ""


def test_the_notice_is_in_the_flow_and_speaks():
    page = (assets.STATIC / "index.html").read_text()
    css = (assets.CSS_DIR / "shell.css").read_text()
    assert re.search(r'</header>\s*<div id="updated" class="updated" role="status"></div>', page)
    assert "position:sticky" in re.search(r"^\.updated\{([^}]*)\}", css, re.M)[1]  # sticky keeps its room, fixed would cover
