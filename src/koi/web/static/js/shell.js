// ---- Top bar (T-477): status sentence, usage, pause/resume, stop. Plain API calls: no AI is needed.
function renderBar(o){
  $("#ver").textContent = "v"+o.version;
  renderSpeed(o);  // also draws the status sentence
  renderUsage(o);
  const p = o.projects.find(x=>x.name===state.selected), b = $("#pauseBtn");
  b.disabled = !p; b.textContent = p && p.paused ? "Resume" : "Pause";
  b.title = p ? `${b.textContent} ${p.name}` : "No project yet";
  const d = $("#disk");
  d.hidden = !o.disk;
  if (o.disk) d.textContent = ".koi " + bytes(o.disk.bytes);
}
// One sentence: koi's speed sentence, or that koi is not running. It opens the speed panel.
function renderStatus(o){
  const b = $("#speedPill"), sp = speedOf(o), on = !!(o && o.supervisor && o.supervisor.running);
  const busy = on && (o.supervisor.activity || o.supervisor.busy) ? `busy: ${o.supervisor.activity || "working"}` : "";
  const txt = !on ? "koi is not running: start it with koi up -d" : sp ? sp.text : "koi is running";
  fill(b, el("span",{}, ...timeNodes(txt)));
  b.disabled = !sp; b.onclick = sp ? ()=>openSpeed() : null;
  b.title = sp ? timeStr([busy, sp.detail || sp.text].filter(Boolean).join(" · ")) + " (click for details)" : busy;
  b.className = "status " + (!on ? "bad" : SPEED_WARN.has(sp && sp.cause) ? "warn" : "ok");
}
function barError(text){
  const b = $("#speedPill"); b.className = "status bad"; b.disabled = true; fill(b, el("span",{}, text));
}
function renderUsage(o){
  const m = $("#meters"); m.replaceChildren();
  if (o.usage && o.usage.windows){
    const stop = (1-(o.usage.reserve_for_me||0))*100;
    for (const w of o.usage.windows){
      const pct = Math.round(w.pct), when = w.resets ? `resets ${fmtTime(w.resets)}` : "reset time unknown";
      const bar = el("span",{class:"bar",role:"meter","aria-valuemin":0,"aria-valuemax":100,"aria-valuenow":w.pct,"aria-label":w.name+" usage","aria-valuetext":`${pct}%, ${when}`});
      bar.append(el("i",{style:`width:${Math.min(w.pct,100)}%`}), el("b",{style:`left:${stop}%`,title:"koi stops here (your reserve)"}));
      m.append(el("span",{class:"meter",title:when}, el("span",{}, w.name), bar, el("span",{}, `${pct}%`)));
    }
  } else m.append(el("span",{}, ...timeNodes(o.gate || "usage: n/a")));
  if (o.image && o.image.warning) m.append(el("span",{class:"tag warn small"}, "⚠ "+o.image.warning));
  if (o.gate) m.title = timeStr(o.gate);
}
$("#pauseBtn").addEventListener("click", ()=>{
  const p = state.overview.projects.find(x=>x.name===state.selected); if (!p) return;
  act(`/api/projects/${encodeURIComponent(p.name)}/${p.paused?"resume":"pause"}`, p.paused?{force:true}:{});
});
$("#stopall").addEventListener("click", ()=>{ if (confirm("Stop every running agent and pause all projects? Work is kept.")) act("/api/stop"); });

// The Board panel's height and the old Settings bar depend on the sticky header, which wraps on narrow windows.
const hdrEl = document.querySelector("header");
const setHdrVar = () => document.documentElement.style.setProperty("--hdr", (getComputedStyle(hdrEl).position==="sticky" ? hdrEl.offsetHeight : 0)+"px");
if (typeof ResizeObserver === "function") new ResizeObserver(setHdrVar).observe(hdrEl); else setHdrVar();

// ---- Routing (T-256, T-477): hash routes #/<place>[/<view>]. Home and Board are the places; the "old" ones
// stay reachable through the "Old pages" link until they are removed. Every tab lives in exactly one place.
const PLACES = {
  home:{title:"Home", tabs:[]},
  board:{title:"Board", tabs:["board","deps","queue"]},
  activity:{title:"Activity", tabs:["runs","history","release"]},
  insights:{title:"Insights", tabs:["models"]},
  settings:{title:"Settings", tabs:["settings","workflow","mcp","maintenance","summary"]},
};
const OLD_PLACES = ["activity","insights","settings"];
const ALL_TABS = ["board","deps","queue","runs","models","maintenance","release","history","summary","settings","workflow","mcp"];
function parseRoute(){
  const [pl, sub] = location.hash.replace(/^#\/?/,"").split("/");
  const place = PLACES[pl] ? pl : "home";
  const tabs = PLACES[place].tabs;
  return {place, tab: tabs.includes(sub) ? sub : (tabs[0]||state.tab)};
}
function applyRoute(focus){
  const {place, tab} = parseRoute();
  const placeChanged = document.body.dataset.place !== place;
  document.body.dataset.place = place;
  setTitle();
  $("#placeH").textContent = PLACES[place].title;
  $("#oldNav").hidden = !OLD_PLACES.includes(place);
  document.querySelectorAll("header a[data-place], #oldNav a").forEach(a=>{ if (a.dataset.place===place) a.setAttribute("aria-current","page"); else a.removeAttribute("aria-current"); });
  document.querySelectorAll(".tabs button").forEach(b=>{
    const here = PLACES[place].tabs.includes(b.dataset.tab), on = here && b.dataset.tab===tab;
    b.hidden = !here || PLACES[place].tabs.length<2; b.classList.toggle("on", on); b.setAttribute("aria-selected", on); b.tabIndex = on?0:-1;
  });
  if (place!=="home"){
    for (const t of ALL_TABS) $("#tab-"+t).hidden = (t!==tab);
    $("#boardTop").hidden = (tab!=="board");
    document.querySelector(".stagebar").hidden = $("#tab-board").hidden;
    if (routed && (state.tab!==tab || focus!==undefined)) showTab(tab);
    state.tab = tab;
  }
  if (focus && placeChanged) { const h = $("#placeH"); h.focus({preventScroll:true}); window.scrollTo(0,0); }
}
function go(place, tab){ location.hash = "#/"+place+(tab?"/"+tab:""); }
let routed = false;
window.addEventListener("hashchange", ()=>{ applyRoute(true); });
// Skip link: focus <main> without touching the hash (a "#main" hash is not a route and would send the user Home).
$("#skipLink").addEventListener("click", e=>{ e.preventDefault(); const m=$("#main"); m.focus(); m.scrollIntoView(); });
document.querySelectorAll(".tabs button").forEach(b=>{
  b.addEventListener("click",()=>go(parseRoute().place, b.dataset.tab));
  b.addEventListener("keydown",e=>{
    if (e.key!=="ArrowRight" && e.key!=="ArrowLeft") return;
    const vis = [...document.querySelectorAll(".tabs button")].filter(x=>!x.hidden); const i = vis.indexOf(b); if (i<0) return;
    const n = vis[(i+(e.key==="ArrowRight"?1:vis.length-1))%vis.length]; e.preventDefault(); go(parseRoute().place, n.dataset.tab); n.focus();
  });
});
function showTab(tab){
  state.tab = tab; if (state.tab==="history") refresh(); if (state.tab==="settings") loadSettings(); if (state.tab==="workflow") loadWorkflow(); if (state.tab==="mcp") loadMcp(); if (state.tab==="models") loadModels(); if (state.tab==="maintenance") loadMaintenance(); if (state.tab==="runs" && state.selected) loadOverhead(state.selected);
}
function setTitle(){
  const place = document.body.dataset.place || "home", n = showNeedsCount.n;
  document.title = (n ? `(${n}) ` : "") + PLACES[place].title + " · koi";
}
