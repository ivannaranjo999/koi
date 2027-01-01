"""T-653: how the pond's koi swim (js/fish.js, pondroom.js): long calm lines, never curled into an "o"."""
import pytest

from test_dashboard_pondloop import loop, node

# stage and box of the words
STAGES = {"desktop": (1250, 640, "{x0:327, y0:200, x1:923, y1:440}"), "phone": (390, 760, "{x0:12, y0:520, x1:378, y1:748}")}

# 5 minutes after 30 s of warm-up, each fish in the water pondHome gives it. Per fish, in percent of the time:
# curled (nose to tail end under half of the spine), bent (under three quarters), nose on the edge of its water;
# then the part of the longer side of its water it visits, and the least part of a side it covers in any 30 s.
SWIM = """
let seed = 7;
Math.random = ()=>(seed = (seed * 48271) %% 2147483647) / 2147483647;  // the same swim every time
pondKois.clear();
[pondWidth, pondHeight, pondBox] = [%d, %d, %s];
for (let i = 0; i < %d; i++) pondKois.set("run/" + i, Object.assign(fishMake("run/" + i, [0,0,0,0], 1), {age0:1, order:i, fresh:true}));
pondHome(true);
const fish = [...pondKois.values()], T = 10000;
const marks = fish.map(()=>({curled:0, bent:0, edge:0, low:1e9, high:-1e9, path:[]}));
for (let t = -1000; t < T; t++) fish.forEach((f, i)=>{
  const s = marks[i], b = f.bounds;
  fishSwim(f, .03, pondWidth);
  if (t < 0) return;
  const [nose, end] = [f.sp[0], f.sp[f.sp.length - 1]], along = b[2] - b[0] > b[3] - b[1] ? 0 : 1;
  const reach = Math.hypot(nose[0] - end[0], nose[1] - end[1]) / ((f.sp.length - 1) * 13 * f.k);
  s.curled += reach < .5; s.bent += reach < .75;
  s.edge += nose[0] <= b[0] + .5 || nose[0] >= b[2] - .5 || nose[1] <= b[1] + .5 || nose[1] >= b[3] - .5;
  s.low = Math.min(s.low, nose[along]); s.high = Math.max(s.high, nose[along]);
  s.path.push([nose[0], nose[1]]);
});
marks.forEach((s, i)=>{
  const b = fish[i].bounds, along = b[2] - b[0] > b[3] - b[1] ? 0 : 1;
  out.push([100 * s.curled / T, 100 * s.bent / T, 100 * s.edge / T, (s.high - s.low) / (b[along + 2] - b[along]), Math.min(...[...Array(10)].map((_, w)=>{
    const p = s.path.slice(w * 1000, w * 1000 + 1000);
    return Math.max(...[0, 1].map(d=>(Math.max(...p.map(q=>q[d])) - Math.min(...p.map(q=>q[d]))) / (b[d + 2] - b[d])));
  }))]);
});
"""


@node
@pytest.mark.parametrize("stage", STAGES)
@pytest.mark.parametrize("fish", [1, 2, 4, 8])
def test_koi_swim_in_long_calm_lines(stage, fish):
    rows = loop(SWIM % (*STAGES[stage], fish))
    assert len(rows) == fish
    for curled, bent, edge, visited, stretch in rows:
        assert curled < 1 and bent < 10 and edge < 5, rows
        assert visited > .75, rows
        assert stretch > .4, rows  # no fish keeps circling in one place: it gets on in every 30 s
