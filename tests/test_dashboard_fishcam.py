"""T-594: Summary's fish (js/fishcam.js): the pond's own fish, followed by a camera that keeps its middle still."""
import json
import shutil
import subprocess

import pytest

from koi.web import assets
from test_dashboard_pondloop import PAGE

node = pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
PARTS = ("water.js", "fishlooks.js", "fish.js", "pondroom.js", "pondlabels.js", "pondflow.js", "pondloop.js", "fishcam.js")

# A canvas that remembers the camera of the last frame, and one row with one agent on Summary.
SETUP = """
let matrix = null;
const film = new Proxy({}, {get:(t, k)=>k==="setTransform" ? (...m)=>{ matrix = m; } :
  k==="createLinearGradient" ? ()=>({addColorStop(){}}) : ()=>{}, set:()=>true});
const square = {clientWidth:112}, canvas = {style:{}, getContext:()=>film};
const summary = (key)=>{ camViews.set(key, {node:square, canvas, born:0}); };
document.body.dataset.place = "summary";
nodes["#pondStage"].clientWidth = nodes["#pondStage"].clientHeight = 0;  // the hidden pond has no size
"""
ROW = "{key:'a/1', order:'x', title:'t', meta:'m', brief:'b', warned:false, open(){}}"


def cam(script):
    code = PAGE + "".join((assets.JS_DIR / n).read_text() for n in PARTS) + SETUP
    code += f"const out = [];\npondShowAgents([{ROW}]);\n{script}\nconsole.log(JSON.stringify(out));"
    done = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@node
def test_the_middle_stays_in_place_over_many_steps_and_nothing_leaves_the_square():
    worst, reach, turned = cam("""
      summary('a/1'); camSync();
      const f = pondKois.get('a/1'); let worst = 0, reach = 0, turned = 0, was = f.h;
      for (let n = 1; n <= 3000; n++){
        camTick(n * 40);
        const [a, , , d, e, g] = matrix, [x, y] = fishMiddle(f), sharp = 2;
        worst = Math.max(worst, Math.abs((a * x + e) / sharp - 56), Math.abs((d * y + g) / sharp - 56));
        // nose with whiskers, tail fin and side fins, around the spine
        f.sp.forEach((p, j)=>{ const more = j === 0 ? 27 : j === f.sp.length - 1 ? 62 : 70;
          reach = Math.max(reach, a / sharp * (Math.hypot(p[0] - x, p[1] - y) + more * f.k)); });
        turned += Math.abs(f.h - was); was = f.h;
      }
      out.push(worst, reach, turned);""")
    assert worst < 1e-6
    assert reach <= 56
    assert turned > 6.3  # it really turned, more than once around in all


@node
@pytest.mark.parametrize("stop", ["document.body.dataset.place='board'", "document.body.dataset.place='pond'",
                                  "document.hidden=true", "camViews.clear()", "camReduce.matches=true"])
def test_no_loop_when_unseen_without_agents_or_with_reduced_motion(stop):
    out = cam(f"summary('a/1'); camSync(); out.push(camFrame > 0); {stop}; camSync(); const a = asked;"
              "out.push(camFrame); camSync(); out.push(asked - a)")
    assert out == [True, 0, 0]


@node
def test_reduced_motion_is_a_still_picture():
    out = cam("camReduce.matches = true; summary('a/1'); camSync(); const f = pondKois.get('a/1'), at = [f.x, f.y];"
              "out.push(!!matrix, camFrame); camSync(); out.push(f.x === at[0] && f.y === at[1])")
    assert out == [True, 0, True]


@node
def test_the_pond_takes_on_the_fish_in_the_pose_summary_showed():
    pose = "f.sp.map(p=>p.map((v, i)=>(v - fishMiddle(f)[i]) / f.k))"
    out = cam(f"""summary('a/1'); camSync(); const f = pondKois.get('a/1'); for (let n = 1; n < 200; n++) camTick(n * 40);
      const before = {pose};
      document.body.dataset.place = 'pond'; nodes["#pondStage"].clientWidth = 800; nodes["#pondStage"].clientHeight = 500;
      pondResize();
      const after = {pose};
      out.push(Math.max(...before.map((p, j)=>Math.hypot(p[0] - after[j][0], p[1] - after[j][1]))),
               pondKois.get('a/1') === f, fishInside(f, f.bounds), !!f.homeless);""")
    assert out[0] < 1e-6 and out[1:] == [True, True, False]


@node
def test_a_fish_the_pond_has_shown_goes_on_from_where_it_is():
    out = cam("""document.body.dataset.place = 'pond'; nodes["#pondStage"].clientWidth = 800;
      nodes["#pondStage"].clientHeight = 500; pondShowAgents([""" + ROW + """]);
      const f = pondKois.get('a/1'), at = [f.x, f.y];
      document.body.dataset.place = 'summary'; summary('a/1'); camSync(); out.push(f.x === at[0] && f.y === at[1], !!f.homeless);
      for (let n = 1; n < 200; n++) camTick(n * 40);
      const then = [f.x, f.y]; document.body.dataset.place = 'pond'; pondResize();
      out.push(f.x === then[0] && f.y === then[1]);""")
    assert out == [True, False, True]


def test_the_fish_is_hidden_from_screen_readers_and_agents_and_work_have_one():
    js = (assets.JS_DIR / "fishcam.js").read_text()
    assert '"aria-hidden":"true"' in js and "fishPaint(" in js and "fishSwim(" in js
    summary = (assets.JS_DIR / "summary.js").read_text()
    assert summary.count("camView(") == 2 and "pondYoung(pondData).map(pondWorkKey)" in summary


@node
def test_a_click_opens_what_the_ponds_label_opens_also_for_work_without_ai():
    code = """
      const el = (tag, attrs, ...kids)=>({tag, attrs, kids, cls:attrs.class || "", style:{setProperty(){}},
        classList:{add(c){ this.of.cls += " " + c; }}, querySelector:()=>({})});
      const make = (...a)=>{ const n = el(...a); n.classList.of = n; return n; };
      const rows = [], list = {children:rows, querySelector:()=>null, append(){}, insertBefore:n=>rows.push(n)};
      const $ = (s)=>s === "#nowList" ? list : {textContent:""};
      const opened = [], fish = [];
      const parseTs = ()=>null, forTime = ()=>"5 min", runButtons = ()=>[], holdFocus = ()=>()=>{}, camKeep = ()=>{};
      const camView = (key, open)=>{ fish.push(open); return null; };
      const homeItem = ()=>make("li", {}), workText = ()=>"", stageSteps = ()=>null;
    """ + "".join((assets.JS_DIR / n).read_text() for n in ("pond.js", "summary.js")).replace("el(\"", "make(\"") + """
      openTicket = (project, ticket)=>opened.push(ticket);
      const state = {project:{name:"p", tickets:[]}};
      pondData = {notes:[], work:[{project:"p", key:"merge:T-2", tickets:["T-2"], title:"m", label:"merge tests, no AI", fish:true},
        {project:"p", key:"refresh:T-3", tickets:["T-3"], title:"r", label:"refreshing branch, no AI", fish:false}], agents:[{project:"p", run:7, ticket:"T-1", role:"builder", role_name:"builder", title:"t",
        warnings:[], signals:{}, cost:"", model:""}]};
      renderNow();
      fish.forEach(open=>open());
      console.log(JSON.stringify([rows.map(r=>r.cls), fish.length, opened]));
    """
    done = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == [["nowrow", "nowrow nowwork", "nowrow nowwork"], 2, ["T-1", "T-2"]]  # short work has no fish yet
