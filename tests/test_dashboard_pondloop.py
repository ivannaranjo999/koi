"""T-563: the living pond (js/pondloop.js, pondlabels.js, fish.js): when it asks for frames, and where labels go."""
import json
import shutil
import subprocess

import pytest

from koi.web import assets

node = pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
FILES = {n: (assets.JS_DIR / n).read_text() for n in ("water.js", "fish.js", "pondlabels.js", "pondloop.js", "pond.js", "summary.js")}


def run_js(code):
    done = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


# A page with just what pondloop.js touches. No WebGL, so it takes the flat-water path too.
PAGE = """
const listeners = {}, on = (name)=>(type, fn)=>{ listeners[name+":"+type] = fn; };
let asked = 0, cancelled = 0, drawn = 0, seen;
const ctx = new Proxy({}, {get:(t, k)=>k==="clearRect" ? ()=>drawn++ : k==="createLinearGradient" ? ()=>({addColorStop(){}}) : ()=>{}, set:()=>true});
const node = (name)=>({clientWidth:800, clientHeight:500, offsetWidth:120, offsetHeight:44, offsetLeft:12, offsetTop:12,
  dataset:{}, style:{}, children:[], textContent:"", classList:{toggle(){}, add(){}, remove(){}}, addEventListener:on(name),
  getContext:(type)=>type==="webgl" ? null : ctx,
  insertBefore(li){ this.children.push(li); li.parentElement = this; }, append(){},
  remove(){ const p = this.parentElement; if (p) p.children.splice(p.children.indexOf(this), 1); }});
const nodes = {};
const $ = (s)=>nodes[s] || (nodes[s] = node(s));
const el = (tag, attrs, ...kids)=>{ const e = Object.assign(node(tag), {dataset:{key:attrs["data-key"]}}); for (const k of kids) if (k) k.parentElement = e; return e; }, fill = ()=>{}, themeNow = ()=>"light";
const reduce = {matches:false, addEventListener:on("reduce")};
const matchMedia = (q)=>q.includes("reduced-motion") ? reduce : {matches:false, addEventListener(){}};
const document = {body:{dataset:{place:"pond"}}, documentElement:{}, hidden:false, addEventListener:on("document"), fonts:{ready:{then(){}}}};
const window = {devicePixelRatio:2};
const requestAnimationFrame = ()=>++asked, cancelAnimationFrame = ()=>cancelled++;
class MutationObserver{ observe(){} }
class ResizeObserver{ observe(){} }
class IntersectionObserver{ constructor(fn){ seen = fn; } observe(){} }
"""
ROW = "{key:'a/1', order:'x', title:'t', meta:'m', brief:'b', warned:false, open(){}}"


def loop(script):
    code = PAGE + FILES["fish.js"] + FILES["pondlabels.js"] + FILES["water.js"] + FILES["pondloop.js"]
    return run_js(code + f"\nconst out = [];\npondShowAgents([{ROW}], 'say');\n{script}\nconsole.log(JSON.stringify(out));")


@node
def test_frames_are_asked_for_only_while_the_pond_is_seen():
    for stop, back in (("document.body.dataset.place='board'; pondSync()", "document.body.dataset.place='pond'; pondSync()"),
                       ("document.hidden=true; listeners['document:visibilitychange']()", "document.hidden=false; pondSync()"),
                       ("seen([{isIntersecting:false}])", "seen([{isIntersecting:true}])")):
        out = loop(f"out.push(pondFrame > 0); {stop}; const a = asked; out.push(pondFrame); pondSync(); out.push(asked - a); "
                   f"{back}; out.push(pondFrame > 0)")
        assert out == [True, 0, 0, True], stop


@node
def test_reduced_motion_draws_a_still_picture_without_frames():
    out = loop("reduce.matches=true; listeners['reduce:change'](); const a = asked, d = drawn; out.push(pondFrame, cancelled);"
               f"pondShowAgents([{ROW}, Object.assign({ROW}, {{key:'a/2'}})], 'say'); out.push(asked - a, drawn > d, pondKois.size);"
               f"pondShowAgents([], 'none'); out.push(asked - a, pondKois.size)")
    assert out == [0, 1, 0, True, 2, 0, 0]


@node
def test_slow_frames_lower_the_resolution_before_the_frame_rate():
    out = loop("out.push(pondSlower(0, 16.7), pondSlower(0, 40), pondSlower(2, 40), pondSlower(3, 90), "
               "POND_LEVELS.map(l=>[l.sharp, l.fps]))")
    assert out == [0, 1, 3, 3, [[1, 60], [.75, 60], [.5, 60], [.5, 30]]]


@node
def test_labels_never_cover_each_other_or_the_text():
    code = FILES["fish.js"] + FILES["pondlabels.js"] + """
    const out = [];
    for (const [w, h, full] of [[1250, 544, [200, 46]], [1250, 440, [240, 46]], [358, 590, [170, 46]], [296, 460, [170, 46]]])
      for (let n = 1; n <= 12; n++) for (const crowd of [false, true]){
        const text = {x0:12, y0:12, x1:220, y1:52};
        const items = [...Array(n)].map((_, i)=>{
          const z = fishZone(i, n, w, h);
          return {x:crowd ? 20 : (z[0] + z[2]) / 2, y:crowd ? 20 : (z[1] + z[3]) / 2, full, short:[130, 44], prev:null};
        });
        const area = {x0:8, y0:8, x1:w - 8, y1:h - 8};
        const places = placeLabels(items, area, [text]);
        const boxes = [text, ...places.map((p, i)=>{ const [bw, bh] = items[i][p.short ? "short" : "full"];
          return {x0:p.x, y0:p.y, x1:p.x + bw, y1:p.y + bh}; })];
        const inside = boxes.slice(1).every(b=>b.x0 >= area.x0 && b.y0 >= area.y0 && b.x1 <= area.x1 && b.y1 <= area.y1);
        const apart = boxes.every((a, i)=>boxes.every((b, j)=>i >= j || a.x1 <= b.x0 || b.x1 <= a.x0 || a.y1 <= b.y0 || b.y1 <= a.y0));
        out.push([w, n, crowd, inside && apart && places.every(p=>!p.hidden)]);
      }
    console.log(JSON.stringify(out));
    """
    assert [row for row in run_js(code) if not row[3]] == []


def test_the_water_is_behind_the_words_and_hidden_from_screen_readers():
    page = assets.page_source()
    assert '<canvas id="pondWater" aria-hidden="true">' in page and '<canvas id="pondShoal" aria-hidden="true">' in page
    assert page.index('id="pondStage"') < page.index('id="pondTags"')
    parts = assets.JS_PARTS
    assert parts.index("fish.js") < parts.index("pondloop.js") < parts.index("pond.js")
    for name in ("water.js", "fish.js", "pondlabels.js", "pondloop.js"):
        assert "innerHTML" not in FILES[name]


def test_label_text_has_a_solid_ground_so_the_water_cannot_lower_its_contrast():
    # --text and --muted on --card meet AA in both themes (test_dashboard_design)
    css = (assets.CSS_DIR / "pond.css").read_text()
    assert ".pondtext,.pondfront .idea,.fishtag{background:var(--card);color:var(--text)}" in css
    assert ".fishtag .meta{color:var(--muted)" in css


@node
def test_the_label_and_now_share_the_warning_mark():
    out = run_js("""
    const el = (tag, attrs, ...kids)=>({tag, cls:attrs.class || "", kids, style:{setProperty(){}}, dataset:{}});
    const text = (n)=>n == null ? "" : typeof n === "string" ? n : n.kids.map(text).join("");
    const find = (n, cls)=>n == null || typeof n === "string" ? [] : [...(n.cls.includes(cls) ? [n] : []), ...n.kids.flatMap(k=>find(k, cls))];
    const parseTs = ()=>null, forTime = ()=>"5 min", runButtons = ()=>[];
    """ + FILES["pond.js"] + FILES["summary.js"] + """
    const state = {};
    const a = {project:"p", run:1, ticket:"T-1", role:"builder", role_name:"builder", title:"t", warnings:["w"], warning_word:"looping",
               signals:{}, running:true, cost:"", model:""};
    const row = pondRow(a), calm = pondRow({...a, warnings:[], warning_word:""});
    console.log(JSON.stringify([row.meta, row.brief, find(nowAgent(a, "k", false), "pbadge").map(text), calm.meta, calm.brief]));
    """)
    mark = "!\u00a0"
    assert out == [f"T-1, builder, 5 min, {mark}looping", f"{mark}T-1, builder", [f"{mark}looping"], "T-1, builder, 5 min", "T-1, builder"]
    assert FILES["pond.js"].count('"!') == 1  # only pondWarn writes the mark
