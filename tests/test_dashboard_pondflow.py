"""T-616: the pond's labels flow along under their fish (js/pondflow.js). A minute of swimming is run in node with
the real loop; only what the page shows (the labels' transforms) is measured."""
import json

import pytest

from tests.test_dashboard_pondloop import FILES, PAGE, node, run_js

# A stage of a given size with the sentence and the idea box on it, and labels that have two sizes.
ROOM = """
let seed = 11;
Math.random = ()=>(seed = (seed * 48271) % 2147483647) / 2147483647;  // the same swim every time
const stage = $("#pondStage");
const words = BOXES.map(([x, y, w, h])=>Object.assign(node("words"), {offsetLeft:x, offsetTop:y, offsetWidth:w, offsetHeight:h}));
$("#pondFront").children = words;
Object.assign(stage, {clientWidth:WIDTH, clientHeight:HEIGHT});
window.devicePixelRatio = 1;
const make = el;
const label = (tag, attrs, ...kids)=>{
  const e = make(tag, attrs, ...kids), has = new Set();
  e.events = {};
  for (const [k, v] of Object.entries(attrs)) if (k.startsWith("on")) e.events[k.slice(2)] = v;
  e.classList = {add:c=>has.add(c), remove:c=>has.delete(c), contains:c=>has.has(c), toggle:(c, on)=>on ? has.add(c) : has.delete(c)};
  e.matches = ()=>true;
  Object.defineProperty(e, "offsetWidth", {get:()=>has.has("short") ? 130 : FULL, configurable:true});
  Object.defineProperty(e, "offsetHeight", {get:()=>has.has("short") ? 44 : 46, configurable:true});
  return e;
};
const rows = n=>[...Array(n)].map((_, i)=>({key:"p/" + i, order:String(100 + i), title:"t", meta:"m", brief:"b", warned:false, open(){}}));
const at = mark=>mark.node.style.transform.match(/-?[\\d.]+/g).map(Number);
const size = mark=>[mark.node.offsetWidth, mark.node.offsetHeight];
let now = 0;
const step = ()=>pondDraw(now += 1000 / 60, 1 / 60);
"""
# name: stage width, height, label width, boxes of the words
PC = (1280, 736, 220, [[56, 77, 600, 150], [56, 250, 580, 110]])
PHONE = (390, 800, 190, [[12, 560, 366, 90], [12, 660, 366, 128]])


def swim(room, script):
    width, height, full, boxes = room
    head = f"const WIDTH = {width}, HEIGHT = {height}, FULL = {full}, BOXES = {json.dumps(boxes)};"
    page = PAGE.replace("const el = ", "let el = ")
    code = head + page + "".join(FILES[n] for n in ("fishlooks.js", "fish.js", "pondroom.js", "pondlabels.js", "pondflow.js", "water.js", "pondloop.js"))
    return run_js(code + ROOM + "el = label;\n" + script)


MINUTE = """
pondShowAgents(rows(COUNT));
const last = new Map(), overlap = new Map();
let far = 0, sum = 0, frames = 0, covered = 0, longest = 0, flips = 0, shorts = new Map();
for (let t = 0; t < 3600; t++){
  step();
  const boxes = [];
  for (const [key, mark] of pondMarks){
    const [x, y] = at(mark), [w, h] = size(mark), f = pondKois.get(key);
    if (last.has(key)) far = Math.max(far, Math.hypot(x - last.get(key)[0], y - last.get(key)[1]));
    last.set(key, [x, y]);
    sum += Math.hypot(x + w / 2 - f.sp[6][0], y + h / 2 - f.sp[6][1]); frames++;
    covered += words.filter(n=>x < n.offsetLeft + n.offsetWidth - 1 && x + w > n.offsetLeft + 1 &&
                               y < n.offsetTop + n.offsetHeight - 1 && y + h > n.offsetTop + 1).length;
    const short = mark.node.classList.contains("short");
    if (shorts.has(key) && shorts.get(key) !== short) flips++;
    shorts.set(key, short);
    boxes.push({key, x, y, w, h});
  }
  boxes.forEach((a, i)=>boxes.slice(i + 1).forEach(b=>{
    const pair = a.key + b.key;
    const on = Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x) > 8 && Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y) > 8;
    overlap.set(pair, on ? (overlap.get(pair) || 0) + 1 : 0);
    longest = Math.max(longest, overlap.get(pair));
  }));
}
console.log(JSON.stringify({far, away:sum / frames, covered, seconds:longest / 60, flips:flips / pondMarks.size}));
"""
# average distance (px) from a label's middle to its own fish with the labels that stayed put (v0.14.17), same swim
BEFORE = {("pc", 1): 122.8, ("pc", 3): 115.2, ("pc", 5): 117.0, ("pc", 12): 92.9,
          ("phone", 1): 106.5, ("phone", 3): 106.1, ("phone", 5): 108.8, ("phone", 12): 93.3}


@node
@pytest.mark.parametrize("name,count", list(BEFORE))
def test_a_minute_of_swimming_no_label_jumps(name, count):
    got = swim(PC if name == "pc" else PHONE, MINUTE.replace("COUNT", str(count)))
    assert got["far"] <= 4.5, got  # px in one frame of 60 a second
    assert got["covered"] == 0, got
    assert got["away"] < BEFORE[name, count], got
    assert got["seconds"] < 5, got  # labels only overlap while they pass
    assert got["flips"] <= 3, got


@node
@pytest.mark.parametrize("room", [PC, PHONE])
def test_a_label_swims_in_below_its_fish(room):
    got = swim(room, """
    pondShowAgents(rows(1)); step();
    pondShowAgents(rows(4));
    let early = 0, inside = 0;
    for (let t = 0; t < 1500; t++){
      step();
      for (const [key, mark] of pondMarks){
        const f = pondKois.get(key), [x] = at(mark), [w] = size(mark);
        if (!f.entering) continue;
        const nose = f.fromLeft ? Math.max(...f.sp.map(p=>p[0])) : Math.min(...f.sp.map(p=>p[0]));
        // no part of the label is in the water before the fish is
        early += f.fromLeft ? nose < 0 && x + w > 1 : nose > WIDTH && x < WIDTH - 1;
      }
    }
    for (const mark of pondMarks.values()){ const [x] = at(mark), [w] = size(mark); inside += x >= 0 && x + w <= WIDTH; }
    console.log(JSON.stringify([early, inside]));
    """)
    assert got == [0, 4]


@node
def test_a_label_under_the_pointer_or_focus_holds_still_and_then_catches_up():
    got = swim(PC, """
    pondShowAgents(rows(3));
    for (let t = 0; t < 120; t++) step();
    const mark = pondMarks.get("p/0"), out = [];
    for (const [on, off] of [["pointerenter", "pointerleave"], ["focus", "blur"]]){
      mark.node.events[on]();
      const start = String(at(mark));
      let moved = 0;
      for (let t = 0; t < 600; t++){ step(); moved += String(at(mark)) !== start; }
      mark.node.events[off]();
      let far = 0, last = at(mark), went = 0;
      for (let t = 0; t < 180; t++){
        step();
        const p = at(mark), d = Math.hypot(p[0] - last[0], p[1] - last[1]);
        far = Math.max(far, d); went += d; last = p;
      }
      out.push(moved, far <= 4.5, went > 20);
    }
    console.log(JSON.stringify(out));
    """)
    assert got == [0, True, True, 0, True, True]


@node
def test_the_label_of_an_ended_agent_goes_with_its_fish_and_is_then_removed():
    got = swim(PC, """
    pondShowAgents(rows(2));
    for (let t = 0; t < 120; t++) step();
    pondShowAgents(rows(1));
    const mark = pondMarks.get("p/1"), out = [mark.node.classList.contains("gone"), mark.node.disabled, pondTags.children.length];
    let far = 0, last = at(mark), went = 0;
    for (let t = 0; t < 30; t++){
      step();
      const p = at(mark), d = Math.hypot(p[0] - last[0], p[1] - last[1]);
      far = Math.max(far, d); went += d; last = p;
    }
    out.push(pondMarks.size, far <= 4.5 && went > 5);
    for (let t = 0; t < 60; t++) step();
    out.push(pondMarks.size, pondTags.children.length);
    console.log(JSON.stringify(out));
    """)
    assert got == [True, True, 2, 2, True, 1, 1]


@node
def test_reduced_motion_moves_no_label_by_itself():
    got = swim(PHONE, """
    reduce.matches = true;
    pondShowAgents(rows(3));
    const before = [...pondMarks.values()].map(at);
    pondShowAgents(rows(3)); pondSync();
    console.log(JSON.stringify([String(before) === String([...pondMarks.values()].map(at)), pondFrame]));
    """)
    assert got == [True, 0]


def test_labels_move_by_transform_only_and_are_not_measured_in_a_frame():
    loop, flow = FILES["pondloop.js"], FILES["pondflow.js"]
    assert "offsetWidth" not in flow and "requestAnimationFrame" not in flow and ".style" not in flow
    labels = loop[loop.index("function pondPut("):loop.index("function pondDraw(")]
    assert "offsetWidth" not in labels and ".style.left" not in labels and ".style.top" not in labels
