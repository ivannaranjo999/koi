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
// The pill: the short speed line, or that koi is stopped. It opens the speed panel; the sentence is its tooltip.
function renderStatus(o){
  const b = $("#speedPill"), sp = speedOf(o), on = !!(o && o.supervisor && o.supervisor.running);
  const busy = on && (o.supervisor.activity || o.supervisor.busy) ? `busy: ${o.supervisor.activity || "working"}` : "";
  const usage = pillUsage(o);
  fill(b, el("span",{class:"stext"}, ...(!on ? [mark("‖ "), "stopped · koi up -d"] : sp ? speedNodes(sp) : [mark("● "), "running"])), usage);
  b.disabled = !sp; b.onclick = sp ? ()=>openSpeed() : null;
  b.title = !on ? "koi is not running: start it with koi up -d" : sp ? timeStr([busy, sp.detail || sp.text].filter(Boolean).join(" · ")) + " (click for details)" : busy;
  b.className = "status " + (!on ? "bad" : SPEED_WARN.has(sp && sp.cause) ? "warn" : "ok") + (!on || !usage || sp && sp.paused ? " say" : "");
}
function barError(text){
  const b = $("#speedPill"); b.className = "status bad say"; b.disabled = true; fill(b, el("span",{class:"stext"}, text));
}
function renderUsage(o){
  const m = $("#meters"); m.replaceChildren();
  if (o.usage && o.usage.windows){
    const stop = (1-(o.usage.reserve_for_me||0))*100;
    for (const w of o.usage.windows){
      const pct = Math.round(w.pct), when = w.resets ? `resets ${fmtTime(w.resets)}` : "reset time unknown";
      const bar = el("span",{class:"bar",role:"meter","aria-valuemin":0,"aria-valuemax":100,"aria-valuenow":w.pct,"aria-label":w.name+" usage","aria-valuetext":`${pct}%, ${when}`});
      bar.append(el("i",{style:`width:${Math.min(w.pct,100)}%`}), el("b",{style:`left:${stop}%`,title:"koi stops here (your reserve)"}));
      m.append(el("span",{class:"meter",title:when}, el("span",{}, w.name), bar, el("span",{}, `${pct}%`),
        el("span",{class:"mreset"}, w.resets ? `resets ${fmtReset(w.resets)}` : "reset ?")));
    }
  } else {  // no meter data: numbers only, the sentence is the tooltip and in the speed panel
    const ws = o.speed && o.speed.windows || [];
    m.append(el("span",{}, ws.length ? ws.map(w=>`${w.name} ${w.pct == null ? "?" : w.pct + "%"}`).join(" · ") : "usage ?"));
  }
  if (o.image && o.image.warning) m.append(el("span",{class:"tag warn small"}, "⚠ "+o.image.warning));
  if (o.gate) m.title = timeStr(o.gate);
}
$("#pauseBtn").addEventListener("click", ()=>{
  const p = state.overview.projects.find(x=>x.name===state.selected); if (!p) return;
  act(`/api/projects/${encodeURIComponent(p.name)}/${p.paused?"resume":"pause"}`, p.paused?{force:true}:{});
});
$("#stopall").addEventListener("click", ()=>{ if (confirm("Stop every running agent and pause all projects? Work is kept.")) act("/api/stop"); });

// The Board panel's height depends on the sticky header, which wraps on narrow windows.
const hdrEl = document.querySelector("header");
const setHdrVar = () => document.documentElement.style.setProperty("--hdr", hdrEl.offsetHeight+"px");
if (typeof ResizeObserver === "function") new ResizeObserver(setHdrVar).observe(hdrEl); else setHdrVar();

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
  if (state.newProject){ go("home"); if (state.overview) renderHome(state.overview); return; }
  state.selected=name; localStorage.setItem("koi.project",name); refresh();
}

// ---- Routing (T-256, T-477): hash routes #/home, #/board[/<tab>] and #/pond.
const PLACES = {
  home:{title:"Home", tabs:[]},
  board:{title:"Board", tabs:["board","deps","queue"]},
  pond:{title:"Pond", tabs:[]},
};
// Any other address (a bookmark of a removed page, a typo) becomes Home, and an unknown Board tab becomes the Board.
// `hash` is the address the page should have, or "" when it is fine as it is.
function parseRoute(){
  const [pl, sub, more] = location.hash.replace(/^#\/?/,"").split("/");
  const place = Object.hasOwn(PLACES, pl) ? pl : "home", tabs = PLACES[place].tabs;
  const known = place===pl && more===undefined && (sub===undefined || tabs.includes(sub));
  return {place, tab: tabs.includes(sub) ? sub : tabs[0], hash: known || !location.hash ? "" : `#/${place}${tabs.includes(sub) ? "/"+sub : ""}`};
}
function applyRoute(focus){
  const {place, tab, hash} = parseRoute();
  if (hash) history.replaceState(null, "", hash);  // replaced, not added: Back must not return to the old address
  const placeChanged = document.body.dataset.place !== place;
  document.body.dataset.place = place;
  setTitle();
  $("#placeH").textContent = PLACES[place].title;
  $("#pond").hidden = place!=="pond";
  $("#places").hidden = place==="pond";
  if (place==="pond") loadPond();  // at once, not at the next refresh
  document.querySelectorAll("header a[data-place]").forEach(a=>{ if (a.dataset.place===place) a.setAttribute("aria-current","page"); else a.removeAttribute("aria-current"); });
  if (place==="board"){
    document.querySelectorAll(".tabs button").forEach(b=>{
      const on = b.dataset.tab===tab;
      b.classList.toggle("on", on); b.setAttribute("aria-selected", on); b.tabIndex = on?0:-1;
    });
    for (const t of PLACES.board.tabs) $("#tab-"+t).hidden = (t!==tab);
    $("#boardTop").hidden = document.querySelector(".stagebar").hidden = (tab!=="board");
  }
  if (focus && placeChanged) { const h = $("#placeH"); h.focus({preventScroll:true}); window.scrollTo(0,0); }
}
function go(place, tab){ location.hash = "#/"+place+(tab?"/"+tab:""); }
window.addEventListener("hashchange", ()=>{ applyRoute(true); });
// Skip link: focus <main> without touching the hash (a "#main" hash is not a route and would send the user Home).
$("#skipLink").addEventListener("click", e=>{ e.preventDefault(); const m=$("#main"); m.focus(); m.scrollIntoView(); });
document.querySelectorAll(".tabs button").forEach((b, i, all)=>{
  b.addEventListener("click",()=>go("board", b.dataset.tab));
  b.addEventListener("keydown",e=>{
    if (e.key!=="ArrowRight" && e.key!=="ArrowLeft") return;
    const n = all[(i+(e.key==="ArrowRight"?1:all.length-1))%all.length]; e.preventDefault(); go("board", n.dataset.tab); n.focus();
  });
});
function setTitle(){
  const place = document.body.dataset.place || "home", n = showNeedsCount.n;
  document.title = (n ? `(${n}) ` : "") + PLACES[place].title + " · koi";
}
