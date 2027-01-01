// ---- The pond's koi: where they swim and how they are drawn on a 2D canvas. One fish per running agent, and a young
// one (age0 below 1) per piece of work without AI;
// the first place comes from its key, so it stays (the look: fishlooks.js). Nothing here runs by itself (pondloop.js).
const FISH_SHAPE = [.42,.74,.93,1,1,.96,.88,.77,.65,.53,.42,.32,.24,.18];  // half width along the spine, nose to tail
const FISH_YOUNG = .4;    // a young koi beside an agent's: 40% of the length
const FISH_LIVELY = 1.6;  // and it swims, turns and beats its tail that much quicker
function fishHash(text){
  let h = 2166136261;
  for (const c of String(text)) h = Math.imul(h ^ c.charCodeAt(0), 16777619);
  return h >>> 0;
}
// A number 0..1 that is always the same for this fish and this use of it.
function fishSeed(hash, n){ return (Math.imul(hash ^ (n * 2654435761), 2246822519) >>> 0) / 4294967296; }
// Smaller fish on phones and when there are many.
function fishScale(count, width){ return (width <= 640 ? .62 : 1) * Math.max(.5, Math.min(1.1, 1.15 - count * .055)); }
// Where the nose and the spine may be in a room, so that fins and tail stay inside it too. In the pond (stage: its
// width and height) a fin may reach past its rim, and under any room into the water kept for the labels
// (ROOM_LABEL): that gives the fish more water to turn in.
function fishBounds([x0, y0, x1, y1], k, stage){
  const m = near=>(near ? 24 : 56) * k, mx = (x1 - x0) / 2, my = (y1 - y0) / 2, [w] = stage || [];
  return [x0 + Math.min(m(stage && x0 === 0), mx), y0 + Math.min(m(stage && y0 === 0), my),
          x1 - Math.min(m(x1 === w), mx), y1 - Math.min(m(stage), my)];
}
function fishHold([x, y], [x0, y0, x1, y1]){ return [Math.max(x0, Math.min(x1, x)), Math.max(y0, Math.min(y1, y))]; }
function fishInside(f, b){ return f.sp.every(p=>p[0] >= b[0] && p[0] <= b[2] && p[1] >= b[1] && p[1] <= b[3]); }
// An entering fish is held on every side but the one it comes from, so no part of it gets under the words.
function fishDoor([x0, y0, x1, y1], fromLeft){ return [fromLeft ? -Infinity : x0, y0, fromLeft ? x1 : Infinity, y1]; }
function fishMake(key, zone, scale){
  const hash = fishHash(key), x = (zone[0] + zone[2]) / 2, y = (zone[1] + zone[3]) / 2, h = fishSeed(hash, 1) * 6.283;
  const size = scale * (.9 + fishSeed(hash, 2) * .2);
  return {key, hash, x, y, h, v:.5, k:size, age0:1, wave:fishSeed(hash, 3) * 6, tx:x, ty:y, zone, leaving:false, age:0,
          sp:FISH_SHAPE.map((_, j)=>[x - Math.cos(h) * j * 13 * size, y - Math.sin(h) * j * 13 * size])};
}
// A fish beside the words comes and goes on the right, so it never passes under them.
function fishLeft(f, width){ return !f.beside && f.x < width / 2; }
// Put a new fish just outside an edge, heading in.
function fishEnter(f, width){
  f.entering = true;
  const left = fishLeft(f, width), dx = (left ? -90 : width + 90) - f.x;
  f.fromLeft = left;
  f.x += dx; f.h = left ? 0 : Math.PI; f.v = 90;
  f.sp = f.sp.map((_, j)=>[f.x - Math.cos(f.h) * j * 13 * f.k, f.y]);
}
// A leaving fish keeps the side it chose; its goal moves with the edge (fishSwim), so it stays outside the pond.
function fishLeave(f, width){ f.leaving = true; f.out = fishLeft(f, width) ? -1 : 1; f.ty = f.y; f.age = 0; }
// Gone once all of it is outside. The age is only a safety net: the widest pond takes well under it.
function fishGone(f, width){ return f.leaving && (f.age > 120 || f.x < -250 * f.k - 40 || f.x > width + 250 * f.k + 40); }
// ---- How a koi steers. Every turn follows from the length of the body, so the body makes a soft C at most.
const FISH_TIGHT = .45;  // the tightest radius, as a part of the spine's length: only to keep off an edge
const FISH_WIDE = .95;   // the radius of an ordinary curve, where the water has room for it
const FISH_EDGE = 14;    // a fish starts to turn this long (at size 1) before it would be too late
// The centre of the circle a fish swims when it turns to side d (1 or -1) with radius r.
function fishCircle(f, d, r){ return [f.x - Math.sin(f.h) * d * r, f.y + Math.cos(f.h) * d * r]; }
// How far that circle would carry the nose past the edges; negative: it fits. Where the water is wide enough the
// whole circle must fit, so there is always a way to turn on; in narrow water only the edges ahead count.
function fishOver(f, d, r, [x0, y0, x1, y1]){
  const [cx, cy] = fishCircle(f, d, r), dx = Math.cos(f.h), dy = Math.sin(f.h);
  const wide = x1 - x0 > 2.6 * r, high = y1 - y0 > 2.6 * r;
  return Math.max(wide || dx > .02 ? cx + r - x1 : -Infinity, wide || dx < -.02 ? x0 - cx + r : -Infinity,
                  high || dy > .02 ? cy + r - y1 : -Infinity, high || dy < -.02 ? y0 - cy + r : -Infinity);
}
// The side to turn to so that the fish stays off the edges; 0 while there is still water ahead.
function fishAvoid(f, r, box){
  const slack = -FISH_EDGE * f.k, right = fishOver(f, 1, r, box), left = fishOver(f, -1, r, box);
  if (Math.min(right, left) <= slack) return 0;
  // the side once chosen is kept, unless the other one is clearly better: no dithering in front of an edge
  const keep = f.avoid || (right <= left ? 1 : -1);
  return (keep > 0 ? right - left : left - right) > 4 * f.k ? -keep : keep;
}
// A goal inside one of the two turning circles would only make the fish circle around it.
function fishReachable(f, [x, y], r){
  return [1, -1].every(d=>{ const [cx, cy] = fishCircle(f, d, r); return Math.hypot(x - cx, y - cy) >= r * .95; });
}
// A new goal anywhere in the water: far enough for a long calm stretch, and away from where the others
// of the room are and want to be. Only when a goal is due, never in every frame.
function fishAim(f, [x0, y0, x1, y1], r){
  const long = Math.max(x1 - x0, y1 - y0);
  let best = null, top = -Infinity;
  for (let i = 0; i < 8; i++){
    const p = [x0 + Math.random() * (x1 - x0), y0 + Math.random() * (y1 - y0)];
    let near = long * .6;
    for (const o of f.mates || []) if (o !== f && !o.leaving)
      near = Math.min(near, Math.hypot(p[0] - o.tx, p[1] - o.ty), Math.hypot(p[0] - o.x, p[1] - o.y));
    const score = Math.min(Math.hypot(p[0] - f.x, p[1] - f.y), long * .75) + near * 1.2 + (fishReachable(f, p, r) ? long : 0);
    if (score > top){ top = score; best = p; }
  }
  [f.tx, f.ty] = best; f.aimed = f.age;
}
// The water a fish must stay in now; null when nothing holds it. An entering fish has its door open, and a
// leaving one is held off the words only: its way out is open.
function fishWater(f){
  const b = f.bounds;
  if (!b) return null;
  if (f.leaving) return [f.beside ? b[0] : -Infinity, b[1], Infinity, b[3]];
  // It has arrived when all of it is in; before that, holding its tail would press the body onto the edge.
  if (f.entering && fishInside(f, b)) f.entering = false;
  return f.entering ? fishDoor(b, f.fromLeft) : b;
}
// width, the pond's of now, is needed for a leaving fish only.
function fishSwim(f, dt, width){
  const hurry = f.leaving, box = fishWater(f), long = (FISH_SHAPE.length - 1) * 13 * f.k;
  const area = f.bounds || f.zone, tight = long * FISH_TIGHT;
  // in narrow water the curves get tighter, down to the tightest the body takes
  const wide = Math.max(tight, Math.min(long * FISH_WIDE, Math.min(area[2] - area[0], area[3] - area[1]) / 2));
  f.age += dt;
  if (hurry){ f.tx = f.out < 0 ? -400 : width + 400; }
  else {
    const since = f.age - (f.aimed || 0);
    if (Math.hypot(f.tx - f.x, f.ty - f.y) < 60 * f.k || since > 30 || since > 1.5 && !fishReachable(f, [f.tx, f.ty], wide))
      fishAim(f, area, wide);
  }
  let turn = Math.atan2(f.ty - f.y, f.tx - f.x) - f.h;
  turn = Math.atan2(Math.sin(turn), Math.cos(turn));
  const lively = f.age0 < 1 ? FISH_LIVELY : 1;
  // now a slow glide, now a little faster
  const glide = hurry ? 1 : 1 + .18 * Math.sin(f.age * .23 + f.hash % 7);
  f.v += ((hurry ? 130 : 34) * Math.min(1, f.k + .2) * lively * glide - f.v) * dt * 1.5;
  f.avoid = box ? fishAvoid(f, tight, box) : 0;
  const most = f.v / (f.avoid || hurry ? tight : wide);
  const want = f.avoid ? f.avoid * most : Math.max(-1, Math.min(1, turn)) * most;
  // a turn builds up and dies away softly, but not in front of an edge
  f.w = f.avoid ? want : (f.w || 0) + (want - (f.w || 0)) * Math.min(1, dt * 2);  // at an edge at once
  f.h += Math.max(-f.v / tight, Math.min(f.v / tight, f.w)) * dt;
  f.wave += dt * (2 + f.v * .045) * lively;
  const heading = f.h + Math.sin(f.wave) * .13, step = 13 * f.k;
  f.x += Math.cos(heading) * f.v * dt; f.y += Math.sin(heading) * f.v * dt;
  // Once it has arrived, a fish never leaves its room: nose and every point of the spine are held inside.
  if (box) [f.x, f.y] = fishHold([f.x, f.y], box);
  f.sp[0] = [f.x, f.y];
  for (let j = 1; j < f.sp.length; j++){
    const p = f.sp[j - 1], q = f.sp[j];
    const a = Math.atan2(q[1] - p[1], q[0] - p[0]) + Math.sin(f.wave - j * .42) * .004 * j;
    f.sp[j] = [p[0] + Math.cos(a) * step, p[1] + Math.sin(a) * step];
    if (box) f.sp[j] = fishHold(f.sp[j], box);
  }
}
// The middle of a fish: the mean of its spine.
function fishMiddle(f){ return [0, 1].map(i=>f.sp.reduce((sum, p)=>sum + p[i], 0) / f.sp.length); }
// Carry a fish to another place and size in the pose it has: its middle goes to [x, y].
function fishCarry(f, [x, y], k){
  const [mx, my] = fishMiddle(f), by = k / f.k;
  f.sp = f.sp.map(p=>[x + (p[0] - mx) * by, y + (p[1] - my) * by]);
  [f.x, f.y] = f.sp[0]; f.k = k;
}
// Where this fish's label wants to be: under its middle. Taken from the mean of the spine and the heading, not
// from the lowest point, so the label does not tremble with each stroke of the tail (T-616).
function fishAnchor(f){
  const [x, y] = fishMiddle(f);
  return [x, y + (Math.abs(Math.sin(f.h)) * 64 + 30) * f.k];
}
// The box a label should leave to the fish itself.
function fishBox(f){
  const xs = f.sp.map(p=>p[0]), ys = f.sp.map(p=>p[1]), m = 20 * f.k;
  return {x0:Math.min(...xs) - m, y0:Math.min(...ys) - m, x1:Math.max(...xs) + m, y1:Math.max(...ys) + m};
}
// time: seconds, for the golden fish's sparks; null in a still picture.
function fishPaint(g, f, time = null){
  const sc = f.k, w = 23 * sc, sp = f.sp, N = sp.length, look = f.look;
  const angle = j=>{ const p = sp[Math.max(0, j - 1)], q = sp[Math.min(N - 1, j + 1)]; return Math.atan2(p[1] - q[1], p[0] - q[0]); };
  const side = (j, m)=>{ const a = angle(j) + Math.PI / 2 * m; return [sp[j][0] + Math.cos(a) * w * FISH_SHAPE[j], sp[j][1] + Math.sin(a) * w * FISH_SHAPE[j]]; };
  const soft = look.fin || look.base;  // fins, tail and whiskers
  const fade = (length, from, to)=>{ const gr = g.createLinearGradient(0, 0, length, 0); gr.addColorStop(0, from); gr.addColorStop(1, to); return gr; };
  const fin = (j, m, len, wide, spread)=>{
    const p = side(j, m * .8);
    g.save(); g.translate(p[0], p[1]); g.rotate(angle(j) + Math.PI - m * spread + Math.sin(f.wave * .8 + j) * .12);
    g.beginPath(); g.moveTo(0, 0);
    g.bezierCurveTo(len * .3, -wide, len * .9, -wide * .9, len, -wide * .1);
    g.bezierCurveTo(len * .9, wide * .7, len * .3, wide * .4, 0, 0);
    g.fillStyle = fade(len, soft + "ee", soft + "44"); g.fill(); g.restore();
  };
  for (const m of [1, -1]){ fin(3, m, 46 * sc, 17 * sc, .95); fin(8, m, 24 * sc, 9 * sc, .6); }
  const end = sp[N - 1], tail = 58 * sc;
  g.save(); g.translate(end[0], end[1]); g.rotate(angle(N - 1) + Math.PI + Math.sin(f.wave - 6) * .28);
  g.fillStyle = fade(tail, soft, soft + "30");
  for (const m of [1, -1]){
    g.beginPath(); g.moveTo(-6 * sc, 0);
    g.bezierCurveTo(tail * .3, m * 5 * sc, tail * .6, m * 24 * sc, tail, m * 21 * sc);
    g.bezierCurveTo(tail * .8, m * 9 * sc, tail * .55, m * 2 * sc, tail * .42, 0);
    g.closePath(); g.fill();
  }
  g.restore();
  const left = sp.map((_, j)=>side(j, 1)), right = sp.map((_, j)=>side(j, -1)), a0 = angle(0);
  const nose = [sp[0][0] + Math.cos(a0) * w * .62, sp[0][1] + Math.sin(a0) * w * .62];
  const outline = [nose, ...left, ...right.reverse()];
  const mid = (a, b)=>[(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
  const body = ()=>{
    g.beginPath(); g.moveTo(...mid(outline[outline.length - 1], outline[0]));
    outline.forEach((p, i)=>{ g.quadraticCurveTo(p[0], p[1], ...mid(p, outline[(i + 1) % outline.length])); });
    g.closePath();
  };
  g.save(); body(); g.fillStyle = look.base; g.fill(); g.clip();  // patches stay on the body
  fishPatches(g, f, angle, w);
  if (look.gold) fishMetal(g, f, angle, w);
  g.lineCap = "round"; g.strokeStyle = "rgba(20,40,40,.13)"; g.lineWidth = w * .9;
  for (const m of [1, -1]){ g.beginPath(); for (let j = 0; j < N; j++) g.lineTo(...side(j, m * 1.25)); g.stroke(); }
  g.strokeStyle = "rgba(255,255,255,.35)"; g.lineWidth = 2.4 * sc; g.beginPath();
  for (let j = 2; j < 11; j++) g.lineTo(...sp[j]);
  g.stroke(); g.restore();
  if (look.rim){ body(); g.strokeStyle = look.rim; g.lineWidth = 1.4 * sc; g.stroke(); }
  g.fillStyle = look.eye || "#13201f";
  for (const m of [1, -1]){
    const a = a0 + Math.PI / 2 * m;
    g.beginPath(); g.arc(sp[0][0] + Math.cos(a) * w * .4 + Math.cos(a0) * w * .12, sp[0][1] + Math.sin(a) * w * .4 + Math.sin(a0) * w * .12, 2.3 * sc, 0, 7); g.fill();
  }
  g.strokeStyle = soft; g.lineWidth = 1.5 * sc;
  for (const m of [1, -1]){
    const a = a0 + m * .75;
    g.beginPath(); g.moveTo(...nose);
    g.quadraticCurveTo(nose[0] + Math.cos(a) * 7 * sc, nose[1] + Math.sin(a) * 7 * sc, nose[0] + Math.cos(a + m * .5) * 12 * sc, nose[1] + Math.sin(a + m * .5) * 12 * sc);
    g.stroke();
  }
  if (look.gold) fishSparks(g, f, time);
}
