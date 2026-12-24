// ---- Data for agents (T-422): DATA rows in Needs you and the checklist in a project's settings.
// Paths and reasons come from agents: they only ever go in through el() as text nodes, never innerHTML.
const DATA_MODES = {snapshot:"copy per run", ro:"original, read-only", rw:"original, writable"};
const dataUrl = (project, verb) => `/api/data/${encodeURIComponent(project)}/${verb}`;

// Needs you. Ticks and the open list of a proposal survive the 4 s refresh in DATA_OPEN.
const DATA_OPEN = new Map();
const FETCH_OPEN = new Set();
// A failed fetch of data.remote (T-498). Fetch again queues a request; the running koi fetches.
function fetchNeedRow(a){
  const key = a.project+" "+a.id, name = `${a.source} of ${a.project}`, busy = a.fetching ? "fetching" : a.queued ? "queued" : "";
  const post = async verb => {
    again.disabled = dismiss.disabled = true;
    const ok = await act(dataUrl(a.project, verb), {id:a.id});
    if (!ok){ again.disabled = !!busy; dismiss.disabled = false; }
  };
  const again = el("button",{type:"button",class:"primary","aria-label":busy ? `Fetch of ${name} is ${busy==="queued"?"queued":"running"}` : `Fetch ${name} again`,
    onclick:()=>post("fetch")}, busy || "Fetch again");
  again.disabled = !!busy;
  const dismiss = el("button",{type:"button",class:"ghost","aria-label":`Dismiss the failed fetch of ${name}`,onclick:()=>post("dismiss")}, "Dismiss");
  const log = a.output ? el("details",{open:FETCH_OPEN.has(key),ontoggle:e=>{ if (e.currentTarget.open) FETCH_OPEN.add(key); else FETCH_OPEN.delete(key); }},
    el("summary",{}, "End of the log"), el("pre",{class:"how",tabindex:0,"aria-label":`Log of the fetch of ${name}`}, a.output)) : null;
  return el("div",{class:"na deploy"},
    el("div",{class:"head"}, el("span",{class:"kind"}, "Fetch failed"), el("span",{class:"muted small"}, a.project),
      el("span",{class:"what"}, a.what), a.finished ? el("span",{class:"muted small"}, relEl(a.finished)) : null),
    el("p",{class:"why"}, ...timeNodes(a.why)), blocksLine(a), log, el("div",{class:"howrow"}, dismiss, again));
}
function dataNeedRow(a){
  if (a.item==="fetch") return fetchNeedRow(a);
  const key = a.project+" "+a.id, proposal = a.item==="proposal";
  if (!DATA_OPEN.has(key)) DATA_OPEN.set(key, {open:false, off:new Set()});
  const ui = DATA_OPEN.get(key);
  const picked = () => a.paths.map(p=>p.path).filter(p=>!ui.off.has(p));
  const post = async (verb, body, msg) => {
    allow.disabled = skip.disabled = true;
    const ok = await act(dataUrl(a.project, verb), {id:a.id, ...body}, msg);
    if (!ok){ skip.disabled = false; label(); }
  };
  const allow = el("button",{type:"button",class:"primary","aria-label":`Allow data for ${a.project}: ${a.what||a.paths[0].path}`,
    onclick:()=>post("allow", proposal ? {paths:picked()} : {})}, "Allow");
  const skip = el("button",{type:"button",class:"ghost","aria-label":`Skip data for ${a.project}: ${a.what||a.paths[0].path}`,title:"koi will not ask for this again",
    onclick:()=>post("skip", {}, `${a.id} skipped; koi will not ask again`)}, "Skip");
  const label = () => {
    const n = picked().length; allow.disabled = !n;
    if (proposal) allow.textContent = n===a.paths.length ? "Allow all" : `Allow ${n} of ${a.paths.length}`;
  };
  label();
  const one = a.paths[0];
  const item = el("div",{class:"na data"}, el("div",{class:"head"},
    el("span",{class:"kind"}, "Data"), el("span",{class:"muted small"}, a.project)),
    el("p",{class:"ntitle"}, proposal ? a.what : ["Let agents use ", el("code",{}, one.path), ` (${one.size_text})?`]));
  const buttons = el("div",{class:"howrow"}, skip, allow);
  if (!proposal){
    item.append(el("p",{class:"why"}, a.asked_by ? ["Asked while working on ", el("a",{href:"#",title:a.asked_by,onclick:e=>{ e.preventDefault(); openTicket(a.project, a.asked_by); }}, "this ticket"), ": "] : "",
      a.reason || "no reason given"), blocksLine(a), buttons);
    return item;
  }
  item.append(el("p",{class:"why"}, a.why), blocksLine(a),
    el("details",{class:"datapick",open:ui.open,ontoggle:e=>{ ui.open = e.currentTarget.open; }}, el("summary",{}, "Choose paths"),
      a.paths.map(p=>{
        const box = el("input",{type:"checkbox",onchange:e=>{ if (e.target.checked) ui.off.delete(p.path); else ui.off.add(p.path); label(); }});
        box.checked = !ui.off.has(p.path);
        return el("label",{class:"datarow"}, box, el("span",{class:"datatxt"}, el("code",{}, p.path), el("span",{class:"muted small"}, [p.size_text, p.source].filter(Boolean).join(" · "))));
      })), buttons);
  return item;
}

// Settings. DAT.rows is what the person edits; it is re-read when the settings page loads or the list is saved.
const DAT = {project:null, view:null, rows:[], err:"", msg:"", adding:""};
function dataTake(project, view){
  Object.assign(DAT, {project, view, rows:(view&&view.checklist||[]).map(r=>({...r})), err:"", msg:"", adding:""});
}
async function loadData(project){
  try{ dataTake(project, await api("/api/data?project="+encodeURIComponent(project))); }
  catch(e){ dataTake(project, {error:e.message}); }
}
function dataRow(r, i){
  const modes = Object.keys(DATA_MODES).filter(m=>m!=="rw" || DAT.view.rw_allowed || r.mode==="rw");
  const box = el("input",{type:"checkbox",id:"data-"+i,onchange:e=>{ r.on = e.target.checked; mode.disabled = !r.on; }});
  box.checked = r.on;
  const mode = el("select",{"aria-label":`How agents get ${r.path}`,onchange:e=>{ r.mode = e.target.value; }},
    modes.map(m=>{ const o = el("option",{value:m}, DATA_MODES[m]); o.selected = m===r.mode; return o; }));
  mode.disabled = !r.on;
  const note = {proposed:"found by koi", asked:"an agent asked", skipped:"skipped before"}[r.state];
  return el("div",{class:"datarow"}, box, el("label",{for:"data-"+i}, el("code",{}, r.path),
    el("span",{class:"muted small"}, [r.size_text, r.source, note].filter(Boolean).join(" · "))), mode);
}
function dataAdd(){
  const path = DAT.adding.trim(); if (!path) return;
  const known = DAT.rows.find(r=>r.path===path);
  if (known) known.on = true; else DAT.rows.push({path, mode:"snapshot", on:true, size_text:"", source:"added by you"});
  DAT.adding = ""; redrawData(); $("#dataAdd").focus();
}
async function saveData(){
  const mounts = DAT.rows.filter(r=>r.on).map(r=>({path:r.path, mode:r.mode}));
  try{
    const r = await api(dataUrl(DAT.project, "mounts"), {mounts, was:DAT.view.mounts});
    dataTake(DAT.project, r.data); DAT.msg = "✓ "+r.message; toast(r.message); loadNeeds();
  }catch(e){ DAT.err = "Not saved: "+e.message; DAT.msg = ""; }
  redrawData(); const b = $("#dataSave"); if (b) b.focus();
}
function dataParts(){
  const v = DAT.view;
  if (!v) return [el("div",{class:"help"}, "Loading…")];
  if (v.error) return [el("div",{class:"err",role:"alert"}, "Can't load the data list: "+v.error)];
  const empty = v.mounts ? "No data is allowed." : "Nothing chosen yet, and koi has found no data.";
  return [
    el("div",{class:"name",id:"data-h"}, "Data for agents"),
    el("div",{class:"help"}, "Agents of this project may use the ticked paths from their next run. A copy per run keeps the original safe."),
    el("div",{role:"group","aria-labelledby":"data-h",class:"datalist"}, DAT.rows.length ? DAT.rows.map(dataRow) : el("p",{class:"muted small"}, empty)),
    el("div",{class:"ctl dataadd"}, el("input",{type:"text",id:"dataAdd","aria-label":"Path to add",placeholder:"/home/me/data/shop.db",value:DAT.adding,
        autocomplete:"off",spellcheck:"false",oninput:e=>{ DAT.adding = e.target.value; },onkeydown:e=>{ if (e.key==="Enter"){ e.preventDefault(); dataAdd(); } }}),
      el("button",{type:"button",class:"ghost",onclick:dataAdd}, "Add")),
    DAT.err ? el("div",{class:"err",role:"alert"}, DAT.err) : null,
    el("div",{class:"ctl datasave"}, el("button",{type:"button",class:"primary",id:"dataSave",onclick:saveData}, "Save data list"),
      v.set_in_project ? el("button",{type:"button",class:"ghost",title:"Remove the list from this project so it follows the machine-wide value",
        onclick:async()=>{ await saveSettings({}, ["runner.mounts"], "Data list now uses the machine-wide value"); await loadData(DAT.project); redrawData(); }}, "use machine-wide value") : null,
      el("span",{class:"muted small",role:"status"}, DAT.msg)),
    el("div",{class:"hint details"}, "Details: ", el("code",{class:"key"}, "runner.mounts")),
  ];
}
function dataSection(){ return fill(el("div",{class:"setf",id:"dataSec"}), dataParts()); }
function redrawData(){ const s = $("#dataSec"); if (s) fill(s, dataParts()); }
// Under the read-only lines of data.remote: when each source was last fetched.
function dataFetched(){
  const rows = DAT.view && DAT.view.remote || [];
  return rows.map(r=>el("div",{class:"muted small"}, r.name+": ", r.fetched ? ["last fetched ", relEl(r.fetched)] : "not fetched yet",
    r.fetching ? " · fetching now" : r.failed ? " · the last fetch failed" : ""));
}
