// ---- The living pond: when it moves, how fast and how sharp, and its labels. The one file of the page
// that asks for animation frames: none while another place is open, the tab is hidden, the pond is scrolled
// away, or motion is reduced (then one still picture, redrawn when agents, size or theme change).
const POND_LEVELS = [{sharp:1, fps:60}, {sharp:.75, fps:60}, {sharp:.5, fps:60}, {sharp:.5, fps:30}];
// Slow frames: lower the resolution first, then draw 30 times a second. It only goes down.
function pondSlower(level, frameMs){
  return level < POND_LEVELS.length - 1 && frameMs > 1000 / POND_LEVELS[level].fps * 1.35 ? level + 1 : level;
}
const pondStage = $("#pondStage"), pondSurface = $("#pondWater"), pondShoal = $("#pondShoal"), pondTags = $("#pondTags");
const pondReduce = matchMedia("(prefers-reduced-motion: reduce)");
const pondKois = new Map();  // key -> fish
const pondMarks = new Map();   // key -> {node, sig, full, short, prev, at, speed, held, gone, open}
const pondFlow = flowState();
let pondGl = null, pondFrame = 0, pondLast = 0, pondInView = true, pondLevel = 0, pondSeen = false;
let pondSnap = true, pondWidth = 0, pondHeight = 0, pondSharp = 1, pondBox = null, pondNight = null, pondDrops = [], pondSpent = 0, pondCounted = 0;

function pondShown(){ return document.body.dataset.place === "pond" && !document.hidden && pondInView; }
// Start or stop the loop; without motion, draw the one still picture instead.
function pondSync(){
  const move = pondShown() && !pondReduce.matches;
  if (move && !pondFrame){ pondLast = 0; pondSpent = pondCounted = 0; pondFrame = requestAnimationFrame(pondTick); }
  if (!move && pondFrame){ cancelAnimationFrame(pondFrame); pondFrame = 0; }
  if (!move && pondShown()){
    for (const [key, f] of pondKois) if (f.leaving) pondKois.delete(key);
    for (const [key, mark] of pondMarks) if (mark.gone !== null) pondDrop(key);
    pondDraw(performance.now(), 0);
  }
}
function pondTick(now){
  pondFrame = requestAnimationFrame(pondTick);
  const gap = pondLast ? now - pondLast : 0;
  if (pondLast && gap < 1000 / POND_LEVELS[pondLevel].fps - 3) return;
  pondLast = now;
  if (gap && gap < 1000){ pondSpent += gap; pondCounted++; }
  if (pondCounted >= 60 || (pondSpent > 3000 && pondCounted >= 8)){  // very slow frames do not wait for 60
    const average = pondSpent / pondCounted;
    pondStage.dataset.frameMs = average.toFixed(1);
    pondLevel = pondSlower(pondLevel, average);
    pondStage.dataset.level = pondLevel;
    pondSpent = pondCounted = 0;
    pondResize();
  }
  pondDraw(now, Math.min(.05, gap / 1000 || .016));
}
// The boxes of the sentence and the idea box on the stage.
function pondTexts(){
  return [...$("#pondFront").children].filter(n=>n.offsetWidth)
    .map(n=>({x0:n.offsetLeft, y0:n.offsetTop, x1:n.offsetLeft + n.offsetWidth, y1:n.offsetTop + n.offsetHeight}));
}
// The stage is high enough for the words and for the water the fish need.
function pondGrow(){
  const words = pondWords(pondTexts()), fish = [...pondKois.values()].filter(f=>!f.leaving).length;
  let height = 0;
  if (words && fish){
    const need = pondNeed(fish, pondStage.clientWidth) + 2 * ROOM_GAP;
    if (pondStage.clientWidth <= 640) height = words.y1 - words.y0 + need;
    else if (pondStage.clientWidth - words.x1 < ROOM_SIDE + ROOM_GAP) height = words.y1 + need;
  }
  const style = height > 520 ? `${Math.ceil(height)}px` : "";
  if (pondStage.style.minHeight !== style) pondStage.style.minHeight = style;
}
function pondResize(){
  pondGrow();
  const width = pondStage.clientWidth, height = pondStage.clientHeight;
  if (!width || !height) return false;
  const sharp = Math.min(window.devicePixelRatio || 1, 1.5) * POND_LEVELS[pondLevel].sharp;
  const words = pondWords(pondTexts()), moved = JSON.stringify(words) !== JSON.stringify(pondBox);
  const unplaced = [...pondKois.values()].some(f=>f.homeless && !f.leaving);  // first seen on Summary (fishcam.js)
  if (width === pondWidth && height === pondHeight && sharp === pondSharp && !moved && !unplaced) return true;
  const resized = width !== pondWidth || height !== pondHeight;
  if (resized || sharp !== pondSharp){
    [pondWidth, pondHeight, pondSharp] = [width, height, sharp];
    for (const c of [pondSurface, pondShoal]){ c.width = Math.round(width * sharp); c.height = Math.round(height * sharp); }
  }
  pondBox = words;
  if (resized || moved || unplaced){
    pondHome(resized);
    if (resized){ pondSnap = true; pondMeasure(); }
  }
  return true;
}
// Give every fish its water and size; `move` puts them there at once (first picture, or a stage of another size).
// A fish that would now be under the words is put into its new water at once too.
function pondHome(move){
  const stay = [...pondKois.values()].filter(f=>!f.leaving).sort((a, b)=>a.order - b.order);
  const rooms = pondRooms(pondWidth, pondHeight, pondBox);
  if (!rooms.length) rooms.push([0, 0, pondWidth, pondHeight]);
  // the young ones do not make the agents' koi smaller: their size follows the number of agents alone
  const share = pondShare(stay.length, rooms), scale = fishScale(stay.filter(f=>f.age0 === 1).length || 1, pondWidth);
  const seen = rooms.map(()=>0), mates = rooms.map(()=>[]);
  stay.forEach((f, i)=>mates[share[i]].push(f));
  stay.forEach((f, i)=>{
    const at = share[i], room = pondSwim(rooms[at]);
    const {zone, size} = pondZone(seen[at]++, share.filter(s=>s === at).length, room);
    const k = pondSize(scale, size, room);
    const own = k * (.9 + fishSeed(f.hash, 2) * .2) * f.age0;
    f.zone = zone;
    f.bounds = fishBounds(room, own, [pondWidth, pondHeight]);
    f.mates = mates[at];
    f.beside = room[0] > 0;
    // A fish Summary has shown goes on in the same pose: it is carried to its water, never made anew.
    if (f.watched){
      if (move || f.homeless || !fishInside(f, f.bounds)){
        fishCarry(f, [(zone[0] + zone[2]) / 2, (zone[1] + zone[3]) / 2], own);
        f.tx = f.x; f.ty = f.y; f.jumped = true;
      } else f.k = own;
      f.watched = f.homeless = f.entering = f.fresh = false;
      return;
    }
    f.k = own;
    if (!move && !f.fresh && (f.entering ? fishInside(f, fishDoor(f.bounds, f.fromLeft)) : fishInside(f, f.bounds))) return;
    Object.assign(f, fishMake(f.key, zone, k * f.age0), {age0:f.age0, order:f.order, fresh:f.fresh, bounds:f.bounds, beside:f.beside, mates:f.mates, entering:false, jumped:true});
    for (let n = 0; n < 90; n++) fishSwim(f, .03);
  });
}
// The size of a label in both forms. Only when its text or the window changes, never in a frame.
function pondMeasure(marks = pondMarks.values()){
  for (const mark of marks){
    const was = mark.node.classList.contains("short");
    for (const size of ["short", "full"]){
      mark.node.classList.toggle("short", size === "short");
      mark[size] = [mark.node.offsetWidth, mark.node.offsetHeight];
    }
    mark.node.classList.toggle("short", was);
    mark.prev = null;
    mark.stale = !mark.full[0];
  }
}
function pondPut(mark, x, y, short, hidden){
  const dot = window.devicePixelRatio || 1, at = v=>Math.round(v * dot) / dot;  // whole device pixels: sharp text
  mark.node.classList.toggle("short", short);
  mark.node.style.visibility = hidden ? "hidden" : "";
  mark.node.style.transform = `translate(${at(x)}px,${at(y)}px)`;
}
function pondDrop(key){
  pondMarks.get(key).node.parentElement.remove();
  pondMarks.delete(key);
}
// Still picture (no frames): every label takes the free place nearest to its fish (pondlabels.js).
function pondLabelsStill(marks, area){
  const blocked = pondTexts();  // the sentence and the idea box: each is a box no label may cover
  const items = marks.map(mark=>{
    const f = pondKois.get(mark.key), [x, y] = fishAnchor(f);
    return {x, y, full:mark.full, short:mark.short, prev:mark.prev, body:fishBox(f)};
  });
  placeLabels(items, area, blocked).forEach((p, i)=>{
    const mark = marks[i];
    mark.prev = p.hidden ? null : [p.x, p.y];
    mark.at = mark.prev; mark.speed = [0, 0];
    pondPut(mark, p.x, p.y, p.short, p.hidden);
  });
}
function pondLabels(dt){
  const area = {x0:8, y0:8, x1:pondWidth - 8, y1:pondHeight - 8};
  let marks = [...pondTags.children].map(li=>pondMarks.get(li.dataset.key));
  // the label of an ended agent goes along with its fish for a moment, fading, then it is removed
  for (const mark of marks) if (mark.gone !== null && ((mark.gone += dt) > 1 || !pondKois.has(mark.key))) pondDrop(mark.key);
  marks = marks.filter(mark=>pondMarks.has(mark.key) && pondKois.has(mark.key));
  if (!dt) return pondLabelsStill(marks, area);
  const words = pondBox;
  const items = marks.map(mark=>{
    const f = pondKois.get(mark.key), [ax, ay] = fishAnchor(f), xs = f.sp.map(p=>p[0]);
    const door = f.leaving ? "both" : f.entering ? (f.fromLeft ? "left" : "right") : null;
    const side = f.beside ? "right" : words && f.y < (words.y0 + words.y1) / 2 ? "above" : "below";
    return {key:mark.key, ax, ay, side, door, nose:door === "left" ? Math.max(...xs) : Math.min(...xs),
            full:mark.full, short:mark.short, shortNow:mark.node.classList.contains("short"),
            held:mark.held && !!mark.at && !pondSnap, at:mark.at, speed:mark.speed, jumped:f.jumped};
  });
  flowStep(pondFlow, items, area, words, dt, pondSnap).forEach((p, i)=>{
    const mark = marks[i];
    pondKois.get(mark.key).jumped = false;
    mark.at = p.hidden ? null : [p.x, p.y];
    mark.prev = mark.at; mark.speed = p.speed;
    pondPut(mark, p.x, p.y, p.short, p.hidden);
  });
  if (marks.length) pondSnap = false;
}
function pondDraw(now, dt){
  if (!pondResize()) return;
  const night = themeNow() === "dark" ? 1 : 0;
  pondNight = pondNight === null || !dt ? night : pondNight + (night - pondNight) * Math.min(1, dt * 3);
  const g = pondShoal.getContext("2d");
  g.setTransform(pondSharp, 0, 0, pondSharp, 0, 0);
  g.clearRect(0, 0, pondWidth, pondHeight);
  for (const [key, f] of pondKois){
    if (dt) fishSwim(f, dt, pondWidth);
    if (fishGone(f, pondWidth)) pondKois.delete(key); else fishPaint(g, f, dt ? now / 1000 : null);
  }
  pondDrops = pondDrops.filter(d=>now - d[2] < 5000);
  if (pondGl) pondGl.draw({fish:pondShoal, width:pondWidth, height:pondHeight, scale:pondSharp, night:pondNight,
                           time:dt ? (now / 1000) % 1000 : 8, drops:dt ? pondDrops : [], now, words:pondBox});
  pondLabels(dt);
}
// The agents and the work of the newest answer. rows: {key, order, title, meta, brief, warned, young, open()}.
function pondShowAgents(rows){
  const keys = new Set(rows.map(r=>r.key));
  for (const [key, mark] of pondMarks) if (!keys.has(key) && mark.gone === null){
    // Nobody is looking: the label and the fish are just gone, so none is found on its way out later.
    if (!pondShown()){ pondDrop(key); pondKois.delete(key); continue; }
    mark.gone = 0; mark.held = false;
    mark.node.classList.add("gone"); mark.node.disabled = true;
    fishLeave(pondKois.get(key), pondWidth);
  }
  rows.slice().sort((a, b)=>a.order.localeCompare(b.order)).forEach((row, i)=>{
    let mark = pondMarks.get(row.key);
    if (!mark){
      // under the pointer or with the keyboard focus a label holds still (T-616)
      let over = false, focused = false;
      const hold = ()=>{ const m = pondMarks.get(row.key); if (m) m.held = over || focused; };
      const node = el("button", {type:"button", class:row.young ? "fishtag young" : "fishtag", "data-fk":"fish " + row.key, "data-ticket":"fish:" + row.key,
        onclick:()=>pondMarks.get(row.key).open(),
        onpointerenter:()=>{ over = true; hold(); }, onpointerleave:()=>{ over = false; hold(); },
        onfocus:()=>{ focused = node.matches(":focus-visible"); hold(); }, onblur:()=>{ focused = false; hold(); }});
      pondTags.insertBefore(el("li", {"data-key":row.key}, node), pondTags.children[i] || null);
      pondMarks.set(row.key, mark = {key:row.key, node, sig:"", prev:null, at:null, speed:[0,0], held:false, gone:null, full:[0,0], short:[0,0]});
      const old = pondKois.get(row.key);
      if (old) old.leaving = false;
      else {
        const taken = new Set([...pondKois.values()].filter(f=>!f.leaving).map(f=>f.look));
        const age = row.young ? FISH_YOUNG : 1;
        pondKois.set(row.key, Object.assign(fishMake(row.key, [0,0,0,0], age), {age0:age, look:fishLookFor(row.key, taken, row.young), fresh:true}));
      }
    }
    if (mark.gone !== null){ mark.gone = null; mark.node.classList.remove("gone"); mark.node.disabled = false; pondKois.get(row.key).leaving = false; }
    mark.open = row.open;
    pondKois.get(row.key).order = i;
    const sig = JSON.stringify([row.title, row.meta, row.brief, row.warned]);
    if (mark.sig !== sig){
      mark.sig = sig; mark.stale = true;
      mark.node.classList.toggle("warned", row.warned);
      fill(mark.node, el("b", {}, row.title), el("span", {class:"meta"}, row.meta), el("span", {class:"brief"}, row.brief));
    }
  });
  if (pondResize()){
    const arriving = pondSeen && !pondReduce.matches;
    pondHome(false);
    for (const f of pondKois.values()){
      if (f.fresh && arriving) fishEnter(f, pondWidth);
      f.fresh = false;
    }
    pondMeasure([...pondMarks.values()].filter(mark=>mark.stale));
    pondSeen = true;
  }
  pondSync();
}
function pondRipple(e, strength){
  if (!pondFrame) return;
  const box = pondStage.getBoundingClientRect();
  pondDrops = [...pondDrops.slice(-9), [e.clientX - box.left, e.clientY - box.top, performance.now(), strength]];
}
(function pondSetUp(){
  const water = ()=>{ pondGl = pondWater(pondSurface); pondStage.classList.toggle("flat", !pondGl); };
  water();
  pondSurface.addEventListener("webglcontextlost", e=>{ e.preventDefault(); pondGl = null; pondStage.classList.add("flat"); pondSync(); });
  pondSurface.addEventListener("webglcontextrestored", ()=>{ water(); pondSync(); });
  let lastMove = [0,0,0];
  pondStage.addEventListener("pointermove", e=>{
    const now = performance.now();
    if (now - lastMove[2] > 170 && Math.hypot(e.clientX - lastMove[0], e.clientY - lastMove[1]) > 46){
      lastMove = [e.clientX, e.clientY, now]; pondRipple(e, .35);
    }
  });
  pondStage.addEventListener("pointerdown", e=>pondRipple(e, 1.2));
  new MutationObserver(pondSync).observe(document.body, {attributes:true, attributeFilter:["data-place"]});
  new MutationObserver(pondSync).observe(document.documentElement, {attributes:true, attributeFilter:["data-theme"]});
  matchMedia("(prefers-color-scheme: light)").addEventListener("change", pondSync);
  pondReduce.addEventListener("change", pondSync);
  document.addEventListener("visibilitychange", pondSync);
  // the words change size (Options, a longer sentence): the fish make room, with or without motion
  const sized = new ResizeObserver(pondSync);
  for (const node of [pondStage, ...$("#pondFront").children]) sized.observe(node);
  new IntersectionObserver(seen=>{ pondInView = seen[seen.length - 1].isIntersecting; pondSync(); }).observe(pondStage);
  document.fonts.ready.then(()=>{ pondMeasure(); pondSync(); });
})();
