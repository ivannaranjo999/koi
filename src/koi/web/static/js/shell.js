// ---- Top bar: the status button, pause/resume, stop. Plain API calls: no AI is needed.
function renderBar(o){
  $("#ver").textContent = "v"+o.version;
  const src = $("#src"); src.href = o.source; src.hidden = !o.source;
  renderSpeed(o);  // draws the status button and the open Speed box
  renderStopPause(o);
  const d = $("#disk");
  d.hidden = !o.disk;
  if (o.disk) d.textContent = ".koi " + bytes(o.disk.bytes);
}
// One pair of buttons. With one project "Pause" and "Stop" say all there is to say. With several, the words
// name the reach: Pause works on the picked project, Stop all on every project, and the Board stops its own.
function renderStopPause(o){
  const p = o.projects.find(x=>x.name===state.selected), b = $("#pauseBtn"), many = o.projects.length > 1;
  b.disabled = !p; b.textContent = (p && p.paused ? "Resume" : "Pause") + (many ? " project" : "");
  b.title = p ? `${p.paused ? "Resume" : "Pause"} ${p.name}` : "No project yet";
  const all = $("#stopall");
  all.textContent = many ? "Stop all projects" : "Stop";
  all.title = many ? "Stop every running agent and pause all projects" : "Stop every running agent and pause the project";
  const own = $("#projStop");
  own.hidden = !many; own.textContent = "Stop this project";
  own.title = p ? `Stop the running agents of ${p.name} and pause it. Other projects go on.` : "";
}
// The one status button: the headline of the server (`glance.headline`), or that koi is stopped. It opens the Speed box.
function statusWords(o){ const sp = speedOf(o); return sp ? shortStr(sp.button) : o.stopped; }
function renderStatus(o){
  const b = $("#speedPill"), sp = speedOf(o);
  b.querySelector(".stext").textContent = statusWords(o);  // the same element stays: a refresh during a press must not lose the click
  b.disabled = false; b.onclick = ()=>openSpeed();
  b.title = o.tip;
  b.className = "status " + (!sp ? "bad" : SPEED_WARN.has(sp.cause) ? "warn" : "ok");
}
function barError(text){
  const b = $("#speedPill"); b.className = "status bad"; b.disabled = true; b.querySelector(".stext").textContent = text;
}
// The windows of the bars: what the meter reports, with the time passed, pace and state of the speed panel's reading.
function usageWindows(o){
  const read = o.speed && o.speed.windows || [], metered = o.usage && o.usage.windows;
  return (metered || read.filter(w=>w.pct != null)).map(w=>{
    const r = read.find(x=>x.name===w.name) || {};
    return {...r, ...w, passed: w.passed ?? r.passed ?? null};
  });
}
// Where koi stops: your reserve, as percent of a window; null when no meter reports it.
function stopAt(o){ return o && o.usage ? (1-(o.usage.reserve_for_me||0))*100 : null; }
$("#pauseBtn").addEventListener("click", ()=>{
  const p = state.overview.projects.find(x=>x.name===state.selected); if (!p) return;
  act(`/api/projects/${encodeURIComponent(p.name)}/${p.paused?"resume":"pause"}`, p.paused?{force:true}:{});
});
$("#stopall").addEventListener("click", ()=>{
  const many = state.overview && state.overview.projects.length > 1;
  if (confirm(`Stop every running agent and pause ${many ? "all projects" : "the project"}? Work is kept.`)) act("/api/stop");
});

// The heights of the pond and of the Board panel depend on the sticky header, which wraps on narrow windows, and on the strip under it (version.js).
const hdrEl = document.querySelector("header");
const setHdrVar = () => {
  document.documentElement.style.setProperty("--bar", hdrEl.offsetHeight+"px");
  document.documentElement.style.setProperty("--hdr", hdrEl.offsetHeight+$("#updated").offsetHeight+"px");
};
if (typeof ResizeObserver === "function"){ const seen = new ResizeObserver(setHdrVar); seen.observe(hdrEl); seen.observe($("#updated")); } else setHdrVar();

// ---- The project picker.
const NEW_PROJECT = "__new__";
function renderShellSelect(o){
  const sel = $("#projSel"); if (document.activeElement===sel) return;
  const names = o.projects.map(p=>p.name); sel.hidden = sel.parentElement.hidden = !names.length;
  if (sel.dataset.names!==names.join("\n")){ sel.dataset.names = names.join("\n"); sel.replaceChildren(...names.map(n=>el("option",{value:n},n)), el("option",{value:NEW_PROJECT},"+ New project\u2026")); }
  sel.value = state.newProject ? NEW_PROJECT : state.selected||"";
}
$("#projSel").addEventListener("change", e=>selectProject(e.target.value));
function selectProject(name){
  state.newProject = name===NEW_PROJECT;
  if (state.newProject){ go("pond"); if (state.overview) renderHome(state.overview); return; }
  state.selected=name; localStorage.setItem("koi.project",name); refresh();
}

// ---- Routing: hash routes #/pond, #/summary and #/board[/<tab>].
const PLACES = {
  pond:{title:"Pond", head:"Pond", tabs:[]},
  summary:{title:"Summary", head:"Today so far", tabs:[]},
  board:{title:"Board", head:"Board", tabs:["board","deps","queue"]},
};
// Any other address (the old #/home, a bookmark of a removed page, a typo) becomes the Pond, and an unknown Board tab
// becomes the Board. `hash` is the address the page should have, or "" when it is fine as it is.
function parseRoute(){
  const [pl, sub, more] = location.hash.replace(/^#\/?/,"").split("/");
  const place = Object.hasOwn(PLACES, pl) ? pl : "pond", tabs = PLACES[place].tabs;
  const known = place===pl && more===undefined && (sub===undefined || tabs.includes(sub));
  return {place, tab: tabs.includes(sub) ? sub : tabs[0], hash: known ? "" : `#/${place}${tabs.includes(sub) ? "/"+sub : ""}`};
}
function applyRoute(focus){
  const {place, tab, hash} = parseRoute();
  if (hash) history.replaceState(null, "", hash);  // replaced, not added: Back must not return to the old address
  const placeChanged = document.body.dataset.place !== place;
  document.body.dataset.place = place;
  setTitle();
  $("#placeH").textContent = PLACES[place].head;
  $("#pond").hidden = place!=="pond";
  $("#summary").hidden = place!=="summary";
  $("#places").hidden = place!=="board";
  if (place!=="board") loadPond();  // at once, not at the next refresh
  document.querySelectorAll("a[data-place]").forEach(a=>{ if (a.dataset.place===place) a.setAttribute("aria-current","page"); else a.removeAttribute("aria-current"); });
  if (place==="board"){
    document.querySelectorAll(".tabs button").forEach(b=>{
      const on = b.dataset.tab===tab;
      b.classList.toggle("on", on); b.setAttribute("aria-selected", on); b.tabIndex = on?0:-1;
    });
    for (const t of PLACES.board.tabs) $("#tab-"+t).hidden = (t!==tab);
    $("#boardTop").hidden = document.querySelector(".stagebar").hidden = (tab!=="board");
  }
  if (focus && placeChanged) { const h = $(applyRoute.to || "#placeH"); h.focus({preventScroll:true}); window.scrollTo(0,0); }
  applyRoute.to = null;
}
function go(place, tab){ location.hash = "#/"+place+(tab?"/"+tab:""); }
// From the Pond's sentence: open the Summary with the keyboard on Needs you.
function goNeeds(){ applyRoute.to = "#needs-h"; go("summary"); }
window.addEventListener("hashchange", ()=>{ applyRoute(true); });
// Skip link: focus <main> without touching the hash (a "#main" hash is not a route and would send the person to the Pond).
$("#skipLink").addEventListener("click", e=>{ e.preventDefault(); const m=$("#main"); m.focus(); m.scrollIntoView(); });
document.querySelectorAll(".tabs button").forEach((b, i, all)=>{
  b.addEventListener("click",()=>go("board", b.dataset.tab));
  b.addEventListener("keydown",e=>{
    if (e.key!=="ArrowRight" && e.key!=="ArrowLeft") return;
    const n = all[(i+(e.key==="ArrowRight"?1:all.length-1))%all.length]; e.preventDefault(); go("board", n.dataset.tab); n.focus();
  });
});
function setTitle(){
  const place = document.body.dataset.place || "pond", n = showNeedsCount.n;
  document.title = (n ? `(${n}) ` : "") + PLACES[place].title + " · koi";
}
