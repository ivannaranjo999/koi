// ---- Summary's fish (T-594): beside the text of each agent of Now swims its own koi of the pond, seen from a
// camera that follows it. It is the very fish of the pond (pondKois), moved by fishSwim and drawn by fishPaint;
// only the camera is here: the fish's middle stays at the middle of its square, the camera never turns.
// One loop for all of them: none while another place is open, the tab is hidden, no agent runs, or motion is reduced.
const CAM_REACH = 148;  // nothing of a fish of size 1 is farther from its middle, however it bends
const CAM_FPS = 30;
const CAM_APPEARS = 800;  // ms: a fish that starts while Summary is open comes quietly
const camViews = new Map();  // key -> {node, canvas, born, open}
const camReduce = matchMedia("(prefers-reduced-motion: reduce)");
let camFrame = 0, camLast = 0, camSeen = false;

function camShown(){ return document.body.dataset.place === "summary" && !document.hidden && camViews.size > 0; }
// The square of one agent's fish. It is for the eye and the pointer only: the row's text is the name.
function camView(key, open){
  let view = camViews.get(key);
  if (!view){
    const canvas = el("canvas", {});
    view = {canvas, born:camSeen && camShown() && !camReduce.matches ? performance.now() : 0};
    view.node = el("div", {class:"nowfish", "aria-hidden":"true", onclick:()=>view.open()}, canvas);
    camViews.set(key, view);
  }
  view.open = open;
  return view.node;
}
// keys: the agents of Now. The others' fish are gone, without a show.
function camKeep(keys){
  for (const key of camViews.keys()) if (!keys.has(key)) camViews.delete(key);
  camSync();
  camSeen = true;
}
// A fish the pond has not placed yet gets open water of its own, and a while of swimming for a natural pose.
function camWatch(f){
  if (f.fresh){
    Object.assign(f, {fresh:false, homeless:true, bounds:null, zone:[f.x - 200, f.y - 130, f.x + 200, f.y + 130]});
    f.tx = f.zone[0]; f.ty = f.zone[1];
    for (let n = 0; n < 90; n++) fishSwim(f, .03);
  }
  f.watched = true;  // the pond takes it on as it is (pondHome)
}
function camPaint(view, f, now, time){
  const size = view.node.clientWidth;
  if (!size) return;
  const sharp = Math.min(window.devicePixelRatio || 1, 2), pixels = Math.round(size * sharp);
  const c = view.canvas, g = c.getContext("2d");
  if (c.width !== pixels) c.width = c.height = pixels;
  g.setTransform(1, 0, 0, 1, 0, 0);
  g.clearRect(0, 0, pixels, pixels);
  // room for the largest fish (1.1) and 4px for its shadow; each keeps its own size, as in the pond
  const own = (size - 8) / (2 * CAM_REACH * 1.1) * (.9 + fishSeed(f.hash, 2) * .2) * f.age0, by = own / f.k;
  const [x, y] = fishMiddle(f);
  g.setTransform(sharp * by, 0, 0, sharp * by, sharp * (size / 2 - x * by), sharp * (size / 2 - y * by));
  fishPaint(g, f, time);
  c.style.opacity = view.born ? Math.min(1, (now - view.born) / CAM_APPEARS) : 1;
}
// dt 0: a still picture.
function camDraw(now, dt){
  for (const [key, view] of camViews){
    const f = pondKois.get(key);
    if (!f) continue;
    camWatch(f);
    if (dt) fishSwim(f, dt, pondWidth);
    camPaint(view, f, now, camReduce.matches ? null : now / 1000);
    if (camReduce.matches) view.born = 0;
  }
}
function camTick(now){
  camFrame = requestAnimationFrame(camTick);
  const gap = camLast ? now - camLast : 0;
  if (camLast && gap < 1000 / CAM_FPS - 3) return;
  camLast = now;
  camDraw(now, Math.min(.05, gap / 1000 || .016));
}
// Start or stop the loop; what is shown is drawn at once, so no square is ever empty for a frame.
function camSync(){
  const move = camShown() && !camReduce.matches;
  if (!move && camFrame){ cancelAnimationFrame(camFrame); camFrame = 0; }
  if (camShown()) camDraw(performance.now(), 0);
  if (move && !camFrame){ camLast = 0; camFrame = requestAnimationFrame(camTick); }
}
(function camSetUp(){
  new MutationObserver(camSync).observe(document.body, {attributes:true, attributeFilter:["data-place"]});
  document.addEventListener("visibilitychange", camSync);
  camReduce.addEventListener("change", camSync);
  matchMedia("(max-width:640px)").addEventListener("change", camSync);  // the square changes size
})();
