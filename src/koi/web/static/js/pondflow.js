// ---- The pond's labels in motion (T-616). Pure: fish places in, label places out, one step per frame of the
// pond's own loop. Every label hangs under its fish as on a soft string: a damped spring with a speed limit,
// so it follows late, calmly and never jumps. Labels nudge each other apart; while they pass, a short overlap
// is allowed. The box of the words is a wall. (The still picture of reduced motion: pondlabels.js.)
const FLOW_PULL = 3.5;       // stiffness of the string (1/s): higher follows closer and trembles more
const FLOW_TOP = 220;        // no label is ever faster than this (px/s), under 4 px a frame
const FLOW_SHORT_AFTER = 2;  // seconds without room before all labels turn short ...
const FLOW_FULL_AFTER = 6;   // ... and seconds with room before they turn full again
const flowState = ()=>({short:null, wait:0, order:new Map()});

// Where a label's top left may be. item.side: which side of the words its fish swims on. item.door: the
// direction a fish comes from or goes to ("left", "right", "both"): that edge of the area is open, so the
// label swims in and out with its fish instead of waiting at the edge.
function flowLimits(item, w, h, area, words){
  const lim = {x0:area.x0, x1:area.x1 - w, y0:area.y0, y1:area.y1 - h};
  if (item.door){ lim.x0 = -Infinity; lim.x1 = Infinity; }
  const wall = {x0:-Infinity, x1:Infinity, y0:-Infinity, y1:Infinity};
  if (words){
    if (item.side === "right") wall.x0 = words.x1 + LABEL_GAP;
    else if (item.side === "above") wall.y1 = words.y0 - LABEL_GAP - h;
    else wall.y0 = words.y1 + LABEL_GAP;
  }
  lim.x0 = Math.max(lim.x0, wall.x0); lim.y0 = Math.max(lim.y0, wall.y0);
  lim.x1 = Math.max(lim.x0, Math.min(lim.x1, wall.x1)); lim.y1 = Math.min(lim.y1, wall.y1);
  return {lim, wall, fits:lim.y1 >= lim.y0 && (item.door || area.x1 - w >= lim.x0)};
}
const flowClamp = (v, lo, hi)=>Math.max(lo, Math.min(hi, v));
// The spot a label wants: under its fish. A fish that swims in leads: its label stays behind the nose.
function flowWant(item, w, lim){
  let x = item.ax - w / 2;
  if (item.door === "left") x = Math.min(x, item.nose - w);
  if (item.door === "right") x = Math.max(x, item.nose);
  return [flowClamp(x, lim.x0, lim.x1), flowClamp(item.ay, lim.y0, Math.max(lim.y0, lim.y1))];
}
// Which of two labels goes left (or up). It is remembered, and changes only when their fish have clearly
// swapped places, so two crossing fish do not make the labels twitch.
function flowSign(order, a, b, axis){
  const key = `${a.key}|${b.key}|${axis}`, d = axis === "y" ? a.ay - b.ay : a.ax - b.ax;
  let sign = order.get(key);
  if (sign === undefined || d * sign < -12) order.set(key, sign = d < 0 ? -1 : d > 0 ? 1 : a.key < b.key ? -1 : 1);
  return sign;
}
function flowRoom(box, axis, sign){
  if (box.held) return 0;
  return Math.max(0, sign < 0 ? box[axis] - box.lim[axis + "0"] : box.lim[axis + "1"] - box[axis]);
}
// Push overlapping labels apart, half each; what one cannot give way, the other does.
function flowApart(boxes, order){
  for (let round = 0; round < 8; round++)
    for (let i = 0; i < boxes.length; i++) for (let j = i + 1; j < boxes.length; j++){
      const a = boxes[i], b = boxes[j];
      const ox = Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x) + LABEL_GAP;
      const oy = Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y) + LABEL_GAP;
      if (ox <= .5 || oy <= .5) continue;
      const tries = (oy < ox + 10 ? ["y", "x"] : ["x", "y"]).map(axis=>{
        const sign = flowSign(order, a, b, axis), over = axis === "y" ? oy : ox;
        return {axis, sign, over, ra:flowRoom(a, axis, sign), rb:flowRoom(b, axis, -sign)};
      });
      const t = tries.find(t=>t.ra + t.rb >= t.over) || tries[0];
      const by = Math.min(t.ra, Math.max(t.over / 2, t.over - t.rb));
      a[t.axis] += t.sign * by;
      b[t.axis] -= t.sign * Math.min(t.rb, t.over - by);
    }
}
// The targets for one label size. crowded: some label finds no room of its own close to its fish.
function flowTargets(items, short, area, words, order){
  const boxes = items.map(item=>{
    const keep = item.held ? item.shortNow : short, [w, h] = item[keep ? "short" : "full"];
    const {lim, wall, fits} = flowLimits(item, w, h, area, words);
    const [x, y] = item.held && item.at ? item.at : flowWant(item, w, lim);
    return {key:item.key, ax:item.ax, ay:item.ay, held:item.held, short:keep, w, h, lim, wall, fits, x, y, wx:x, wy:y};
  });
  flowApart(boxes, order);
  const crowded = boxes.some((a, i)=>!a.fits || Math.hypot(a.x - a.wx, a.y - a.wy) > 2.5 * a.h ||
    boxes.some((b, j)=>i < j && Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x) > 2 &&
                                  Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y) > 2));
  return {boxes, crowded};
}
// Full or short, for all labels. It changes only for a reason that has lasted; `now` takes it at once.
function flowSize(state, items, area, words, dt, now){
  const full = flowTargets(items, false, area, words, state.order);
  if (now || state.short === null){ state.short = full.crowded; state.wait = 0; }
  else if (full.crowded !== state.short){
    state.wait += dt;
    if (state.wait >= (state.short ? FLOW_FULL_AFTER : FLOW_SHORT_AFTER)){ state.short = full.crowded; state.wait = 0; }
  } else state.wait = 0;
  return state.short || items.some(item=>item.held && item.shortNow) ? flowTargets(items, state.short, area, words, state.order) : full;
}
// One step of the string for one axis: critically damped, the same at every frame rate.
function flowSpring(at, speed, to, dt){
  const off = at - to, t = (speed + FLOW_PULL * off) * dt, fade = Math.exp(-FLOW_PULL * dt);
  return [to + (off + t) * fade, (speed - FLOW_PULL * t) * fade];
}
// items: {key, ax, ay (under the fish), nose, side, door, full:[w,h], short:[w,h], shortNow, held,
//         at:[x,y]|null, speed:[vx,vy], jumped}. `now` (first picture, another window size) places at once.
// Returns [{x, y, short, hidden, speed}] in the order of items.
function flowStep(state, items, area, words, dt, now){
  if (!items.length) return [];
  const {boxes} = flowSize(state, items, area, words, dt, now);
  return boxes.map((box, i)=>{
    const item = items[i], hidden = !box.fits, short = box.short;
    if (hidden || now || item.jumped || !item.at) return {x:box.x, y:box.y, short, hidden, speed:[0, 0]};
    let [x, y] = item.at, [vx, vy] = item.speed;
    if (item.held) vx = vy = 0;
    else {
      [x, vx] = flowSpring(x, vx, box.x, dt);
      [y, vy] = flowSpring(y, vy, box.y, dt);
      const gone = Math.hypot(x - item.at[0], y - item.at[1]), most = FLOW_TOP * dt;
      if (gone > most){
        const part = most / gone;
        x = item.at[0] + (x - item.at[0]) * part; y = item.at[1] + (y - item.at[1]) * part;
        vx *= part; vy *= part;
      }
    }
    // the words are never covered, whatever the string says
    x = flowClamp(x, box.wall.x0, box.wall.x1); y = flowClamp(y, box.wall.y0, box.wall.y1);
    return {x, y, short, hidden, speed:[vx, vy]};
  });
}
