"""T-563: the living pond (js/pondloop.js, pondlabels.js, fish.js): when it asks for frames, and where labels go."""
import json
import re
import shutil
import subprocess

import pytest

from webpage import page_source
from koi.web import assets

node = pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
FILES = {n: (assets.JS_DIR / n).read_text() for n in ("water.js", "fishlooks.js", "fish.js", "pondroom.js", "pondlabels.js", "pondflow.js", "pondloop.js", "pond.js", "summary.js")}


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
  dataset:{}, style:{}, children:[], textContent:"", classList:{toggle(){}, add(){}, remove(){}, contains:()=>false}, addEventListener:on(name),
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
    code = PAGE + FILES["fishlooks.js"] + FILES["fish.js"] + FILES["pondroom.js"] + FILES["pondlabels.js"] + FILES.get("pondflow.js", "") + FILES["water.js"] + FILES["pondloop.js"]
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
    code = FILES["pondroom.js"] + FILES["pondlabels.js"] + """
    const out = [];
    for (const [w, h, full] of [[1250, 544, [200, 46]], [1250, 440, [240, 46]], [358, 590, [170, 46]], [296, 460, [170, 46]]])
      for (let n = 1; n <= 12; n++) for (const crowd of [false, true]){
        const text = {x0:12, y0:12, x1:220, y1:52};
        const items = [...Array(n)].map((_, i)=>{
          const z = pondZone(i, n, [0, 0, w, h]).zone;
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


@node
def test_a_label_stays_close_to_its_fish_rather_than_step_far_aside_for_another():
    code = FILES["pondroom.js"] + FILES["pondlabels.js"] + """
    const area = {x0:8, y0:8, x1:382, y1:700};
    const at = height=>placeLabels([{x:195, y:200, full:[170, 46], short:[130, 44], prev:null,
      body:{x0:0, y0:150, x1:390, y1:200 + height}}], area, [])[0].y;
    console.log(JSON.stringify([at(30), at(120)]));
    """
    close, far = run_js(code)
    assert close != 200 and abs(close - 200) <= 60  # just past the fish
    assert far == 200  # no place close by: under its own fish, over the other one


def test_the_water_is_behind_the_words_and_hidden_from_screen_readers():
    page = page_source()
    assert '<canvas id="pondWater" aria-hidden="true">' in page and '<canvas id="pondShoal" aria-hidden="true">' in page
    assert page.index('id="pondStage"') < page.index('id="pondTags"')
    parts = assets.JS_PARTS
    assert parts.index("fish.js") < parts.index("pondloop.js") < parts.index("pond.js")
    for name in ("water.js", "fishlooks.js", "fish.js", "pondroom.js", "pondlabels.js", "pondflow.js", "pondloop.js"):
        assert "innerHTML" not in FILES[name]


def test_label_text_has_a_solid_ground_and_the_sentence_has_none():
    # --text and --muted on --card meet AA in both themes (test_dashboard_design)
    css = (assets.CSS_DIR / "pond.css").read_text()
    assert ".pondfront .idea,.fishtag{background:var(--card);color:var(--text)}" in css
    assert ".fishtag .meta{color:var(--muted)" in css
    assert ".pondtext{color:var(--text)}" in css and ".pondtext{background" not in css
    assert "c=ca(q+G*.05)*mix(.08,1.,m)" in FILES["water.js"]  # the light is calm behind the words


@node
def test_no_fish_ever_swims_under_the_words():
    code = FILES["fish.js"] + FILES["pondroom.js"] + """
    const out = [];
    // stage, words: desktop, desktop with Options open, phone, phone with Options open (the page has grown)
    for (const [w, h, x0, y0, x1, y1] of [[1280, 736, 56, 77, 838, 300], [1280, 736, 56, 77, 838, 520],
                                          [390, 780, 12, 540, 378, 768], [390, 900, 12, 390, 378, 888]])
      for (const n of [1, 2, 3, 12]){
        const rooms = pondRooms(w, h, {x0, y0, x1, y1}), share = pondShare(n, rooms), seen = rooms.map(()=>0);
        let bad = 0;
        for (let i = 0; i < n; i++){
          const room = rooms[share[i]], {zone, size} = pondZone(seen[share[i]]++, share.filter(s=>s === share[i]).length, room);
          const f = fishMake("run/" + i, zone, Math.max(.22, Math.min(fishScale(n, w), size / 200)));
          f.bounds = fishBounds(room, f.k);
          for (let t = 0; t < 2000; t++){
            fishSwim(f, .03);
            bad += f.sp.filter(p=>p[0] > x0 && p[0] < x1 && p[1] > y0 && p[1] < y1).length;
            bad += f.sp.filter(p=>p[0] < 0 || p[0] > w || p[1] < 0 || p[1] > h).length;
          }
        }
        out.push([w, h, n, rooms.length > 0, bad]);
      }
    console.log(JSON.stringify(out));
    """
    assert [row for row in run_js(code) if not (row[3] and row[4] == 0)] == []


def test_the_sentence_is_readable_on_the_calm_water():
    def lum(rgb):
        c = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in rgb]
        return .2126 * c[0] + .7152 * c[1] + .0722 * c[2]

    # the water's own colours (water.js), against --text of the two themes (tokens.css)
    tokens = (assets.CSS_DIR / "tokens.css").read_text()
    texts = [tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)) for h in re.findall(r"--text:#([0-9a-fA-F]{6})", tokens)]
    waters = [tuple(map(float, m.split(","))) for m in re.findall(r"vec3\((\.\d+,\.\d+,\.\d+)\)", FILES["water.js"])]
    assert len(waters) == 4 and len(texts) >= 2
    for text in texts:
        ground = waters[2:] if lum(text) > .5 else waters[:2]  # night water under light text, day under dark
        for water in ground:
            hi, lo = sorted((lum(text), lum(water)), reverse=True)
            assert (hi + .05) / (lo + .05) >= 7


@node
def test_the_label_and_now_share_the_warning_mark():
    out = run_js("""
    const el = (tag, attrs, ...kids)=>({tag, cls:attrs.class || "", kids, style:{setProperty(){}}, dataset:{}});
    const text = (n)=>n == null ? "" : typeof n === "string" ? n : n.kids.map(text).join("");
    const find = (n, cls)=>n == null || typeof n === "string" ? [] : [...(n.cls.includes(cls) ? [n] : []), ...n.kids.flatMap(k=>find(k, cls))];
    const parseTs = ()=>null, forTime = ()=>"5 min", runButtons = ()=>[], camView = ()=>null;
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


# T-615: desktop (also with Options open and narrow beside room), phone, small phone; stage and box of the words
ENTRY_PAGES = ("[[1280, 736, [56, 77, 838, 300]], [1280, 736, [56, 77, 838, 520]], [1280, 736, [400, 200, 1060, 420]], "
               "[900, 700, [20, 40, 680, 300]], [390, 780, [12, 540, 378, 768]], [390, 900, [12, 390, 378, 888]], "
               "[320, 780, [12, 540, 308, 768]]]")


@node
def test_a_fish_that_swims_in_keeps_its_shape_and_stays_off_the_words():
    code = FILES["fish.js"] + FILES["pondroom.js"] + """
    let seed = 7;
    Math.random = ()=>(seed = (seed * 48271) % 2147483647) / 2147483647;  // the same swim every time
    const length = f=>f.sp.slice(1).reduce((s, p, j)=>s + Math.hypot(p[0] - f.sp[j][0], p[1] - f.sp[j][1]), 0) / (13 * 13 * f.k);
    const out = [];
    for (const [w, h, [x0, y0, x1, y1]] of """ + ENTRY_PAGES + """)
      for (const n of [1, 2, 3, 6, 12]){
        const rooms = pondRooms(w, h, {x0, y0, x1, y1}), share = pondShare(n, rooms), seen = rooms.map(()=>0);
        let shortest = 1, under = 0, unfinished = 0;
        for (let i = 0; i < n; i++){
          const at = share[i], room = pondSwim(rooms[at]);
          const {zone, size} = pondZone(seen[at]++, share.filter(s=>s === at).length, room);
          for (let again = 0; again < 8; again++){
            const f = fishMake("run/" + i + "/" + again, zone, Math.max(.22, Math.min(fishScale(n, w), size / 200)));
            f.bounds = fishBounds(room, f.k); f.beside = room[0] > 0;
            fishEnter(f, w);
            for (let t = 0; t < 2000; t++){
              fishSwim(f, .03);
              shortest = Math.min(shortest, length(f));
              under += f.sp.filter(p=>p[0] > x0 && p[0] < x1 && p[1] > y0 && p[1] < y1).length;
            }
            unfinished += f.entering ? 1 : 0;
          }
        }
        out.push([w, h, y1, n, +shortest.toFixed(2), under, unfinished]);
      }
    console.log(JSON.stringify(out));
    """
    assert [row for row in run_js(code) if not (row[4] >= .95 and row[5] == 0 and row[6] == 0)] == []


@node
def test_a_room_that_changes_under_an_entering_fish():
    # The stage keeps its size and the words move: a fish that still fits keeps swimming, else it is put in its new water.
    out = loop("const f = pondKois.get('a/1'); fishEnter(f, 800); const x = f.x; pondHome(false); out.push(f.entering, f.x === x);"
               "f.sp = f.sp.map(p=>[p[0], 20]); pondBox = {x0:0, y0:0, x1:800, y1:200}; pondHome(false);"
               "out.push(f.entering, f.sp.every(p=>p[1] > 200))")
    assert out == [True, True, False, True]


@node
def test_a_leaving_fish_swims_out_of_the_pond_of_now():
    # T-617: the width when leaving, the width while swimming, and a second width from the given second on
    code = FILES["fish.js"] + """
    let seed = 7;
    Math.random = ()=>(seed = (seed * 48271) % 2147483647) / 2147483647;
    const out = [];
    for (const [from, seen, later] of [[1280, 1280], [5120, 5120], [1280, 1920], [1900, 2560], [1280, 1280, 2560],
                                       [1900, 1900, 5120], [2560, 2560, 1280], [5120, 5120, 390], [390, 390, 1280]]){
      let inside = 0, circled = 0;
      for (let i = 0; i < 150; i++){
        const zone = [0, 0, from, 700], f = fishMake("run/" + i, zone, fishScale(1 + i % 12, from));
        f.x = Math.random() * from; f.y = Math.random() * 700; f.v = 34;
        f.sp = f.sp.map((_, j)=>[f.x - Math.cos(f.h) * j * 13 * f.k, f.y - Math.sin(f.h) * j * 13 * f.k]);
        fishLeave(f, from);
        let width = seen, turned = 0, t = 0;
        while (!fishGone(f, width) && t < 10000){
          if (later && t++ === 100) width = later;  // three seconds into the way out
          else if (!later) t++;
          const h = f.h;
          fishSwim(f, .03, width);
          turned += Math.abs(f.h - h);
        }
        inside += f.sp.every(p=>p[0] < 0 || p[0] > width) ? 0 : 1;
        circled += turned > 2 * Math.PI ? 1 : 0;
      }
      out.push([from, seen, later || null, inside, circled]);
    }
    console.log(JSON.stringify(out));
    """
    assert [row for row in run_js(code) if row[3] or row[4]] == []


@node
def test_agents_that_end_while_the_pond_is_not_seen_leave_no_fish():
    for away in ("document.hidden=true;", "document.body.dataset.place='summary';", "seen([{isIntersecting:false}]);"):
        out = loop(f"{away} pondSync(); pondShowAgents([], 'none'); out.push(pondKois.size)")
        assert out == [0], away
    assert loop("pondShowAgents([], 'none'); out.push(pondKois.size, pondKois.get('a/1').leaving)") == [1, True]


@node
def test_a_young_koi_is_forty_percent_of_an_agents_never_golden_and_quicker():
    young = ROW.replace("key:'a/1'", "key:'work:p/merge:T-1', young:true")
    out = loop(f"pondShowAgents([{ROW}, {young}]); const [a, y] = [...pondKois.values()];"
               "const long = f=>f.k / (.9 + fishSeed(f.hash, 2) * .2); out.push(long(y) / long(a), y.age0, a.age0);"
               "let gold = 0; for (let n = 0; n < 800; n++) if (fishLookFor('work:p/' + n, new Set(), true).gold) gold++;"
               "out.push(gold);"
               "const beat = age0=>{ const f = Object.assign(fishMake('s', [0,0,900,900], .5), {age0, v:20}), w = f.wave;"
               "fishSwim(f, .03); return f.wave - w; }; out.push(beat(FISH_YOUNG) > beat(1))")
    ratio, young_age, agent_age, gold, quicker = out
    assert ratio == pytest.approx(.4, abs=.05)
    assert (young_age, agent_age, gold, quicker) == (.4, 1, 0, True)


@node
def test_the_label_of_work_is_its_title_the_words_of_the_label_and_the_time():
    glance = (assets.JS_DIR / "glance.js").read_text()
    work_text = next(line for line in glance.splitlines() if line.startswith("function workText("))
    code = "const forTime = ()=>'3 min', location = {};\n" + work_text + "\n" + FILES["pond.js"] + """
      const work = [{project:"p", key:"merge:T-1", tickets:["T-1"], title:"Receipts", label:"merge tests, no AI", since:"x", fish:true},
                    {project:"p", key:"refresh:T-2", tickets:["T-2"], title:"r", label:"refreshing branch, no AI", fish:false}];
      console.log(JSON.stringify(pondYoung({work}).map(pondYoungRow).map(r=>[r.key, r.title, r.meta, r.brief, r.young])));
    """
    assert run_js(code) == [["work:p/merge:T-1", "Receipts", "merge tests, no AI, 3 min", "merge tests, no AI", True]]
