// ---- Data for agents (T-422): DATA rows in Needs you.
// Paths and reasons come from agents: they only ever go in through el() as text nodes, never innerHTML.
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
