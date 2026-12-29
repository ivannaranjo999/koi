// ---- Gates and failed deploys (T-466): "waits for your OK" rows with screenshots, and deploys to try again.
// Titles, checklists, file names and logs come from agents: they only go in through el() as text nodes.
// What the person typed per gate survives the 4 s refresh and is shared by Needs you and the ticket view.
const GATE_DRAFTS = new Map(), DEPLOY_OPEN = new Set();
const sinceNodes = (before, ts) => [before, whenEl(ts)];
const gateKey = g => [g.project, g.ticket, g.id].join(" ");

// A redraw keeps the keyboard where it was: same row, same control (and the cursor in a text box).
function redrawKeeping(box, rows){
  const controls = row => [...row.querySelectorAll("a,textarea,input,button,summary")];
  const on = document.activeElement, held = on && box.contains(on) ? on.closest("[data-row]") : null;
  const at = held ? {row:held.dataset.row, i:controls(held).indexOf(on), from:on.selectionStart, to:on.selectionEnd} : null;
  box.replaceChildren(...rows);
  const again = at && rows.find(r=>r.dataset.row===at.row);
  const target = again && controls(again)[at.i];
  if (target){ target.focus({preventScroll:true}); if (at.from!=null) target.setSelectionRange(at.from, at.to); }
}

function gateShots(g){
  if (!g.shots.length) return el("p",{class:"muted small"}, "No screenshots for this ticket.");
  const shots = el("div",{class:"shots gateshots"}, ...g.shots.map(s=>el("a",{href:s.url,target:"_blank",rel:"noopener",title:s.name},
    el("img",{src:s.url,alt:s.name,loading:"lazy"}))));
  return g.shots_left_out ? el("div",{}, el("p",{class:"muted small"}, g.shots_left_out), shots) : shots;
}

// One gate. onDone(message) runs after koi stored the decision; inTicket leaves out the ticket link.
function gateRow(g, {inTicket=false, onDone=null}={}){
  const key = gateKey(g), name = g.title || g.ticket;
  const base = `/api/gates/${encodeURIComponent(g.ticket)}/${encodeURIComponent(g.id)}`;
  const send = async (verb, body) => {
    const off = [...row.querySelectorAll("button,textarea")]; off.forEach(x=>{ x.disabled = true; });
    const r = await act(`${base}/${verb}`, {project:g.project, ...body});
    if (!r){ off.forEach(x=>{ x.disabled = false; }); return; }
    GATE_DRAFTS.delete(key);
    if (onDone) onDone(r.message);
  };
  const input = el("textarea",{rows:2,maxlength:4000,"data-gate":key,"aria-label":`What to change: ${name}`,
    placeholder:"What should change?", oninput:e=>{
      GATE_DRAFTS.set(key, e.target.value);
      for (const other of document.querySelectorAll("textarea[data-gate]")) if (other!==input && other.dataset.gate===key) other.value = e.target.value;
    }});
  input.value = GATE_DRAFTS.get(key) || "";
  const answer = e => {
    e.preventDefault();
    if (!input.value.trim()){ toast("Write what to change first.", true); input.focus(); return; }
    send("answer", {text:input.value});
  };
  input.addEventListener("keydown", e=>{ if (e.key==="Enter" && (e.ctrlKey||e.metaKey)) answer(e); });
  const row = el("div",{class:"na gate","data-row":key},
    el("div",{class:"head"},
      inTicket ? el("b",{}, g.id) : [el("span",{class:"kind"}, "Your OK"), el("span",{class:"muted small"}, g.project)],
      el("span",{class:"tag warn"}, ...(g.since ? sinceNodes("waits for your OK since ", g.since) : ["waits for your OK"]))),
    inTicket ? null : titleLink(g.project, g.ticket, g.title),
    g.changed ? el("p",{class:"why"}, g.changed) : null,
    blocksLine(g),
    gateShots(g),
    g.checklist.length ? el("ul",{class:"checklist","aria-label":"What to check"}, ...g.checklist.map(c=>el("li",{}, c))) : null,
    el("form",{class:"gateform",onsubmit:answer},
      el("button",{type:"button",class:"primary","aria-label":`Approve ${name}`,onclick:()=>send("approve", {})}, "Approve"),
      input,
      el("button",{"aria-label":`Answer ${name}`}, "Answer")));
  return row;
}

function deployRow(d){
  const key = d.project+" "+d.env, name = `${d.env} of ${d.project}`;
  const post = async (verb, button) => {
    button.disabled = true;
    const ok = await act(`/api/deploys/${encodeURIComponent(d.env)}/${verb}`, {project:d.project});
    if (!ok) button.disabled = false;
  };
  const again = el("button",{type:"button",class:"primary","aria-label":d.queued?`Deploy of ${name} is queued`:`Try the deploy of ${name} again`,
    onclick:e=>{ if (confirm(`Deploy to ${d.env} of ${d.project} again?`)) post("retry", e.currentTarget); }}, d.queued ? "queued" : "Try again");
  again.disabled = d.queued;
  const log = d.output ? el("details",{open:DEPLOY_OPEN.has(key),ontoggle:e=>{ if (e.currentTarget.open) DEPLOY_OPEN.add(key); else DEPLOY_OPEN.delete(key); }},
    el("summary",{}, "End of the log"), el("pre",{class:"how",tabindex:0,"aria-label":`Log of the deploy to ${name}`}, d.output)) : null;
  return el("div",{class:"na deploy","data-row":key},
    el("div",{class:"head"},
      el("span",{class:"kind"}, "Deploy failed"),
      el("span",{class:"muted small"}, d.project),
      d.finished ? el("span",{class:"muted small"}, relEl(d.finished)) : null),
    el("p",{class:"ntitle"}, `${d.env} · ${d.what || "unknown commit"}`),
    el("p",{class:"why"}, d.result),
    blocksLine(d),
    log,
    el("div",{class:"howrow"},
      el("button",{type:"button",class:"ghost","aria-label":`Dismiss the failed deploy of ${name}`,onclick:e=>post("dismiss", e.currentTarget)}, "Dismiss"),
      again));
}

// Needs you: loads and draws gates, held tickets (holds.js) and failed deploys. Returns how many rows there are, or null when unknown.
async function loadGates(){
  let d;
  try{ d = await api("/api/gates"); }
  catch(e){
    $("#gatesErr").textContent = "Can't load what waits for your OK: "+e.message;
    return loadGates.count || null;  // rows already on the page stay, with what was typed
  }
  $("#gatesErr").textContent = "";
  renderGateList("#gatesList", d.gates||[], gateRow);
  renderGateList("#holdsList", d.holds||[], holdRow);
  renderGateList("#deploysList", d.deploys||[], deployRow);
  const live = new Set((d.gates||[]).map(gateKey));
  for (const k of GATE_DRAFTS.keys()) if (!live.has(k)) GATE_DRAFTS.delete(k);
  const held = new Set((d.holds||[]).map(holdKey));
  for (const k of HOLD_DRAFTS.keys()) if (!held.has(k)) HOLD_DRAFTS.delete(k);
  return loadGates.count = (d.gates||[]).length + (d.holds||[]).length + (d.deploys||[]).length;
}
function renderGateList(selector, list, draw){
  const box = $(selector), key = JSON.stringify(list);
  if (key===box.dataset.shown) return;  // nothing changed: keep the inputs and the focus
  box.dataset.shown = key;
  redrawKeeping(box, list.map(x=>draw(x)));
}

// Ticket view: the same row; once decided it turns into a line of text (the sheet is not redrawn by the refresh).
function ticketGate(t){
  if (!t.gate) return null;
  const row = gateRow(t.gate, {inTicket:true, onDone:msg=>{
    const done = el("p",{class:"muted",tabindex:-1}, msg+". koi moves the ticket within a few seconds."); row.replaceWith(done); done.focus(); }});
  return el("div",{class:"ingate"}, row);
}
