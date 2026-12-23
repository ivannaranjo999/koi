async function refresh(){
  try{
    const o = await api("/api/overview"); state.overview = o;
    if (!state.selected && o.projects.length) state.selected = o.projects[0].name;
    renderHeader(o); renderShellSelect(o); renderProjects(o); renderAgents(o);
    if (document.activeElement!==$("#ideaProject")) renderIdeaSelect(o);
    for (const r of o.requests||[]) if (!seen.has(r.request)){ seen.add(r.request); if (booted) toast(r.message, !r.ok); }
    booted = true;
    await loadLan();
    await loadNeeds();
    await loadSweeps();
    await loadDecisions();
    await loadQueue();
    await renderProject();
  }catch(e){ $("#sup").textContent = "dashboard can't reach its data: "+e.message; }
}
const seen = new Set(); let booted = false;

// Decisions feed (T-235): plain sentences from /api/decisions. Text nodes only, never innerHTML.
function decisionList(list, withTicket){
  return el("ul",{class:"decfeed"}, ...list.map(d=>el("li",{},
    relEl(d.ts), " ",
    withTicket && d.ticket_id ? el("a",{href:"#",onclick:e=>{ e.preventDefault(); openTicket(d.project, d.ticket_id); }}, d.ticket_id) : null,
    withTicket && d.ticket_id ? " " : "",
    el("span",{class:"tag"}, d.kind), " ", ...timeNodes([d.choice, d.reason].filter(Boolean).join(" - ")),
    d.timing ? el("div",{class:"muted small"}, d.timing) : null)));
}
async function loadDecisions(){
  const box = $("#decisionsList");
  try{
    const list = (await api("/api/decisions?limit=8")).decisions || [];
    box.replaceChildren(list.length ? decisionList(list, true) : el("p",{class:"muted small"},"No decisions recorded yet."));
  }catch(e){ box.replaceChildren(el("p",{class:"muted small"},"Can't load decisions: "+e.message)); }
}

// "Needs you": open human actions from GET /api/actions (blocking first, hidden when none).
// Agent text only ever goes in through el() as text nodes, never innerHTML.
async function loadNeeds(){
  const ng = await loadGates(), asked = await loadQuestions();  // null: unknown
  const nq = ng===null && asked===null ? null : (ng||0) + (asked||0);  // rows drawn outside #needsList
  let list;
  try{ list = (await api("/api/actions")).actions || []; }
  catch(e){ renderNeeds(null, nq, e.message); return; }
  renderNeeds(list.slice().sort((a,b)=>(b.blocking?1:0)-(a.blocking?1:0)), nq);
}
// The count sits next to "Needs you" and in the browser tab's title.
function showNeedsCount(n){
  $("#needsN").textContent = n ? String(n) : "";
  showNeedsCount.n = n || 0; setTitle();
}
function setTitle(){
  const place = document.body.dataset.place || "home", n = showNeedsCount.n;
  document.title = (n ? `(${n}) ` : "") + PLACES[place].title + " · koi";
}
function renderNeeds(list, nq, error){
  const box = $("#needs");
  if (error){ renderNeeds.last = null; box.classList.remove("calm"); showNeedsCount(nq); $("#needsList").replaceChildren(el("p",{class:"muted small"}, "Can't load open actions: "+error)); return; }
  const key = JSON.stringify([list, nq]);
  if (key===renderNeeds.last) return;  // the page refreshes every 4 s: keep the buttons (and focus) when nothing changed
  renderNeeds.last = key;
  const n = list.length + (nq||0), calm = !n && nq!==null;
  box.classList.toggle("calm", calm);
  showNeedsCount(n);
  const body = $("#needsList"); body.replaceChildren();
  if (calm) body.append(el("div",{class:"empty lily"}, lilyPad(), el("p",{}, "Nothing needs you. The pond is calm.")));
  for (const a of list){
    if (a.kind==="data"){ body.append(dataNeedRow(a)); continue; }
    const btn = el("button",{class:"primary", "aria-label":`Mark ${a.ticket} ${a.id} done`, onclick:async e=>{
      const b = e.currentTarget; b.disabled = true;
      const ok = await act(`/api/actions/${encodeURIComponent(a.ticket)}/${encodeURIComponent(a.id)}/resolve`, {project:a.project}, `${a.ticket} ${a.id} marked done`);
      if (!ok) b.disabled = false;
    }}, "Mark done");
    const st = a.setting;
    const apply = st && a.can_apply ? el("button",{class:"primary", "aria-label":`Apply ${st.key} = ${st.value} for ${a.ticket} ${a.id}`, title:`Writes ${st.key} (${st.scope}${st.name?" "+st.name:""}) and marks this done`, onclick:async e=>{
      const b = e.currentTarget; b.disabled = true;
      const ok = await act(`/api/actions/${encodeURIComponent(a.ticket)}/${encodeURIComponent(a.id)}/apply`, {project:a.project}, `${a.ticket} ${a.id} applied`);
      if (!ok) b.disabled = false;
    }}, `Apply ${st.key} = ${st.value}`) : null;
    const head = el("div",{class:"head"},
      a.kind==="tools" ? el("b",{}, a.title) : el("a",{href:"#", onclick:e=>{ e.preventDefault(); openTicket(a.project, a.ticket); }, title:a.title||""}, a.ticket),
      el("span",{class:"muted small"}, a.project),
      a.blocking ? el("span",{class:"tag blk", title:"the ticket cannot be done until this is resolved"}, "blocking") : null,
      el("span",{class:"what"}, a.id+" · "+(a.what||"")),
      apply, btn);
    const item = el("div",{class:"na"}, head);
    if (a.why) item.append(el("p",{class:"why"}, a.why));
    if (a.how){
      item.append(el("pre",{class:"how", tabindex:0, "aria-label":`How to do ${a.id}`}, a.how),
        el("div",{class:"howrow"}, el("button",{class:"ghost small", onclick:()=>copyText(a.how)}, "Copy")));
    }
    body.append(item);
  }
}
// "Test sweeps": latest sweep per branch from GET /api/sweeps (hidden when none). Text nodes only.
async function loadSweeps(){
  let list = [];
  try{ list = (await api("/api/sweeps")).sweeps || []; }catch(e){ list = []; }
  const box = $("#sweeps"); box.hidden = !list.length;
  const body = $("#sweepsList"); body.replaceChildren();
  for (const s of list){
    const bad = s.failing.length;
    const head = el("div",{class:"head"},
      el("span",{class:"tag"+(bad?" blk":"")}, bad ? `${bad} failing` : "ok"),
      el("b",{}, `${s.project} · ${s.branch||"?"}`),
      el("span",{class:"muted small", title:fmtTime(s.ts)}, `${relTime(s.ts)} · ${s.sha?String(s.sha).slice(0,7):""} · ${Math.round(s.duration_s)}s`));
    const item = el("div",{class:"na"}, head);
    if (bad) item.append(el("p",{class:"why"}, "Failing: "+s.failing.join(", ")));
    if (s.flaky.length) item.append(el("p",{class:"why"}, "Flaky: "+s.flaky.join(", ")));
    if (s.trend.length>1) item.append(el("p",{class:"muted small", title:"duration of the last sweeps, oldest first"}, "Duration trend: "+s.trend.map(t=>Math.round(t.duration_s)+"s").join(" → ")));
    body.append(item);
  }
}
function copyText(text){
  if (!navigator.clipboard) return toast("Copy is not available here: select the text and copy it.", true);
  navigator.clipboard.writeText(text).then(()=>toast("Copied."), ()=>toast("Copy failed: select the text and copy it.", true));
}

$("#ideaProject").addEventListener("change", syncIdeaMode);
$("#ideaSend").addEventListener("click", async ()=>{
  const text = $("#ideaText").value.trim(); const proj = $("#ideaProject").value;
  if (!text) return toast("Write the idea first.", true);
  const priority = Number($("#ideaPriority").value);
  const kind = $("#ideaBug").checked ? "bug" : "feature";
  let r;
  if (proj==="__new__"){
    const name = $("#newName").value.trim();
    if (!name) return toast("Name the new project.", true);
    r = await act("/api/projects",{mode:"new", name, idea:text, auto_merge:true, kind});
    if (r) state.selected = name.toLowerCase().replace(/\s+/g,"-");
  } else r = await act(`/api/projects/${proj}/ideas`,{text, priority, kind});
  if (r){ $("#ideaText").value=""; $("#newName").value=""; $("#ideaPriority").value="3"; $("#ideaBug").checked=false; }
});
$("#ideaText").addEventListener("keydown", e=>{ if (e.key==="Enter" && (e.ctrlKey||e.metaKey)) $("#ideaSend").click(); });
// "Add": detect the setup for the path (what koi found, editable), then add with the chosen values.
let addDet = null;
const ADD_FIELDS = [["name","Name",""],["base_branch","Release branch","branch"],["work_branch","Work branch","branch"],["verify","Test command","verify"]];
function addVal(id){ const e=$("#"+id); return e ? e.value.trim() : ""; }
async function detectRepo(){
  const repo=$("#addRepo").value.trim(), box=$("#addDetect"); addDet=null; box.replaceChildren();
  if(!repo) return;
  let d; try{ d = await api("/api/detect",{repo}); }catch(e){ d={error:e.message}; }
  if($("#addRepo").value.trim()!==repo) return;
  if(d.error){ box.textContent = d.error+" - Add still works with defaults."; return; }
  addDet = d;
  const src = d.verify_source ? `detected from ${d.verify_source}` : "nothing detected";
  const row = (id,label,val,hint)=>el("label",{class:"small"},label+" ",el("input",{id,value:val||"",placeholder:hint||""}),hint?el("span",{class:"muted"}," "+hint):"");
  const sel = el("select",{id:"addRunner"},...["docker","local"].map(r=>el("option",{value:r,selected:r===d.runner},r)));
  box.append(row("addName","Name",repo.replace(/\/+$/,"").split("/").pop(),""),
    row("addBase","Release branch",d.base_branch,"detected"), row("addWork","Work branch",d.work_branch||"","dev/develop if present"),
    row("addVerify","Test command",d.verify_command,src),
    el("label",{class:"small"},"Runner ",sel,el("span",{class:"muted"},d.docker?" Docker found":" Docker not found")),
    el("div",{},`Host: ${d.git_host}. Rules files: ${d.rules_files.join(", ")||"none"}. AI CLIs: ${d.ai_clis.join(", ")||"none"}.`));
}
$("#addRepo").addEventListener("change", detectRepo);
$("#addBtn").addEventListener("click", ()=>{ const repo=$("#addRepo").value.trim(); if(!repo) return toast("Path to a git repository, please.", true);
  const body={mode:"add", repo, auto_merge:$("#addMerge").checked};
  if(addDet){ const v={name:addVal("addName"),base_branch:addVal("addBase"),work_branch:addVal("addWork"),verify:addVal("addVerify"),runner:addVal("addRunner")}; for(const k in v) if(v[k]) body[k]=v[k]; }
  act("/api/projects",body).then(r=>{ if(r){ $("#addRepo").value=""; $("#addDetect").replaceChildren(); addDet=null; } }); });
$("#stopall").addEventListener("click", ()=>{ if (confirm("Stop every running agent and pause all projects? Work is kept.")) act("/api/stop"); });
$("#projPause").addEventListener("click", ()=>{ const p = state.overview.projects.find(x=>x.name===state.selected); act(`/api/projects/${state.selected}/${p.paused?"resume":"pause"}`, p.paused?{force:true}:{}); });
$("#projStop").addEventListener("click", ()=>{ if (confirm(`Stop the running agents of ${state.selected} and pause it?`)) act(`/api/projects/${state.selected}/stop`); });
// ---- Shell routing (T-256): five places, hash routes #/<place>[/<view>]. Every old tab lives in exactly one place.
const PLACES = {
  home:{title:"Home", tabs:[]},
  board:{title:"Board", tabs:["board","deps","queue"]},
  activity:{title:"Activity", tabs:["runs","history","release"]},
  insights:{title:"Insights", tabs:["models"]},
  settings:{title:"Settings", tabs:["settings","workflow","mcp","maintenance","summary"]},
};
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
  document.querySelectorAll("#shell a").forEach(a=>{ if (a.dataset.place===place) a.setAttribute("aria-current","page"); else a.removeAttribute("aria-current"); });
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
$("#dClose").addEventListener("click", closeDrawer);
document.addEventListener("keydown", e=>{ if (e.key==="Escape") closeDrawer(); });

// The panel's height depends on the header, which wraps on narrow windows.
const hdrEl = document.querySelector("header");
const setHdrVar = () => document.documentElement.style.setProperty("--hdr", hdrEl.offsetHeight+"px");
if (typeof ResizeObserver === "function") new ResizeObserver(setHdrVar).observe(hdrEl); else setHdrVar();

applyRoute(false); refresh().then(()=>{ routed = true; const r = parseRoute(); if (r.place!=="home") showTab(r.tab); }); setInterval(refresh, 4000);
