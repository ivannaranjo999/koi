// ---- Ticket view (T-480): title, a short description, one sentence on where it is and why it waits,
// what it needs from you, proof and actions. Everything else is built only when "Details" is opened.
// Ticket text, reasons and questions come from agents: they only go in through el() as text nodes.
// Shortened text keeps no half of a bold or code mark, so mdInline does not show it as raw text.
function clip(text, max){
  if (text.length<=max) return text;
  let s = text.slice(0, max).replace(/\s+\S*$/,"");
  for (const mark of ["`","**"]) if (s.split(mark).length%2===0){ const at = s.lastIndexOf(mark); s = s.slice(0, at)+s.slice(at+mark.length); }
  return s+"…";
}

// The first paragraph under "## Goal", or else the first paragraph of the text (markdown, for mdInline).
function shortAbout(body){
  const lines = String(body||"").split("\n");
  const goal = lines.findIndex(l=>/^#+\s*goal\b/i.test(l));
  const out = [];
  for (const line of lines.slice(goal+1)){
    const l = line.trim();
    if (!l || l.startsWith("#") || l.startsWith("```")){ if (out.length) break; continue; }
    out.push(l.replace(/^([-*]|\d+\.)\s+/,""));
  }
  return clip(out.join(" "), 280);
}

// The queue's row for this ticket: {list, entry}, or null when the queue says nothing about it.
function queueEntry(snap, id){
  if (!snap) return null;
  const lists = {running:snap.running, merge:snap.merge_queue, waiting:(snap.waiting||[]).flatMap(g=>g.entries||[]), next:snap.next};
  for (const [list, rows] of Object.entries(lists)){
    const entry = (rows||[]).find(e=>e.id===id);
    if (entry) return {list, entry};
  }
  return null;
}

// One sentence: where the ticket is and why it waits.
function whereSentence(t, snap){
  if (t.gate) return t.gate.since ? sinceNodes("It waits for your OK since ", t.gate.since).concat(".") : ["It waits for your OK."];
  if (t.waiting_since) return nextStepText(t);
  if (t.status==="needs_human"){
    const why = t.blocked && t.blocked.reason;
    return why ? mdInline("It stopped and waits for you: "+clip(why, 200)) : ["It stopped and waits for you."];
  }
  if (t.status==="split"){
    const n = /\((\d+ of \d+ done)\)/.exec(t.split_summary||"");
    return [`Split into smaller tickets${n?` (${n[1]})`:""}: it is done when they are.`];
  }
  if (t.status==="dropped") return ["Dropped: nothing more will happen."];
  if (t.status==="done" || t.status==="paused" || t.status==="failed") return nextStepText(t);
  if (t.run) return [`The ${t.run.role} is working on it now.`];
  const q = queueEntry(snap, t.id);
  if (q){
    const stage = stageLabel(t.status);
    if (q.list==="running") return [`${stage}: koi is working on it now.`];
    if (q.list==="next") return [`${stage}: it starts when an agent is free.`];
    const r = (q.entry.reasons||[])[0];
    const why = q.list==="merge" ? q.entry.text || "it is in line to be merged" : r && qText(r);
    if (why) return timeNodes(`${stage}, waiting: ${clip(String(why).replace(/\.$/,""), 200)}.`);
  }
  return nextStepText(t);
}

// The answer field of a ticket that stopped (needs_human), or the planner's own questions that hold it.
function ticketNeed(t, base){
  const asked = ticketQuestions(t);
  const own = t.waiting_since && asked && t.blocked && t.blocked.reason.startsWith("planner has questions");
  if (own) return [el("div",{class:"blocked"}, el("h3",{},"Needs your decision"),
    el("p",{}, "It goes back to planning when every question that waits is answered."), asked)];
  if (!t.blocked) return asked ? [asked] : [];
  const b = t.blocked;
  const ans = el("textarea",{id:"blockedAnswer","aria-label":"Your answer",placeholder:"Your answer to the agents"});
  const send = async ()=>{
    if (!ans.value.trim()) return toast("Write your answer first.", true);
    if (await act(`${base}/retry`,{note:ans.value})) closeDrawer();
  };
  ans.addEventListener("keydown", e=>{ if (e.key==="Enter" && (e.ctrlKey||e.metaKey)) send(); });
  return [el("div",{class:"blocked"}, el("h3",{},"Needs your decision"),
    b.reason && b.reason.length>200 ? el("p",{}, ...mdInline(b.reason)) : null,
    b.questions.length ? el("ul",{}, ...b.questions.map(q=>el("li",{}, ...mdInline(q)))) : null,
    el("p",{class:"muted small"}, `Your answer goes to the agents as a note and the ticket continues from ${b.return_to||"planned"}.`),
    el("label",{for:"blockedAnswer"},"Your answer"), ans,
    el("div",{class:"row"}, el("button",{type:"button",class:"fit primary",onclick:send},"Send answer & continue"))), asked];
}

// The action that fits the state comes first; the rest stay quiet. A successful action redraws the view.
function ticketActions(t, project, base){
  const run = async (verb, body)=>{ if (await act(`${base}/${verb}`, body)) openTicket(project, t.id); };
  const note = el("input",{placeholder:"optional note for the agents","aria-label":"Note for the agents"});
  const button = (label, onclick)=>el("button",{type:"button",class:"fit ghost",onclick}, label);
  const retry = button("Retry", ()=>run("retry",{note:note.value}));
  const pause = t.status==="paused" ? button("Resume", ()=>run("resume")) : button("Pause", ()=>run("pause"));
  const done = button("Mark done", ()=>{ if (confirm("Mark this ticket done?")) run("done"); });
  const list = t.status==="done" || t.status==="dropped" ? [retry]
    : t.status==="paused" ? [pause, retry, done]
    : t.status==="needs_human" || t.status==="failed" ? [retry, done, pause]
    : [pause, retry, done];
  if (!t.blocked && !t.gate && !t.waiting_since && t.status!=="done" && t.status!=="dropped") list[0].className = "fit primary";
  let prio = null;
  if (t.status==="backlog" || t.status==="planned"){
    const sel = prioSelect("Ticket priority", t.priority);
    prio = el("div",{class:"row"}, sel, button("Set priority", ()=>run("priority",{priority:Number(sel.value)})));
  }
  const bug = (t.kind||"feature")!=="bug" ? button("Mark as bug", ()=>run("kind",{kind:"bug"})) : null;
  return [note, el("div",{class:"row acts"}, ...list, bug), prio];
}

// Details: the rest of what koi knows about the ticket.
function ticketDetails(t, project){
  const [front, body] = splitFront(t.text);
  const runs = el("table",{}, el("tbody",{}, ...t.runs.map(r=>el("tr",{}, el("td",{}, r.role), el("td",{}, r.model+(r.effort&&r.effort!=="default"?`, ${r.effort} effort`:""), r.model_reason?el("div",{class:"muted small"},r.model_reason):null), el("td",{}, r.outcome||r.status), el("td",{}, money(r.cost)), el("td",{}, el("button",{type:"button",class:"ghost","aria-label":`transcript of run ${r.id}`,onclick:()=>openRun(project,r)},"transcript"))))));
  const dl = el("dl",{class:"muted small"}, ...[["Ticket id",t.id],["Project",project],["Status key",t.status],...ticketSummaryItems(t).filter(i=>i[2]!=="status").map(i=>[i[0],i[1]])]
    .flatMap(([k,v])=>[el("dt",{},k), el("dd",{}, v)]));
  return [
    sec("Full text", body ? mdView(body) : el("p",{class:"muted"},"No description yet."), t.split_summary ? el("p",{class:"muted"}, t.split_summary) : null),
    sec("Status",
      el("div",{class:"tags"}, el("span",{class:"pill "+t.status}, t.status), el("span",{class:"tag"}, t.kind||"feature"), t.complexity?el("span",{class:"tag"},t.complexity):null, t.risk==="sensitive"?el("span",{class:"tag warn"},"sensitive"):null, prioTag(t)),
      ...Object.entries(t.shares_with||{}).map(([o,f])=>el("p",{class:"muted"}, `shares ${f.join(", ")} with ${o} (will merge)`)),
      ...(t.warnings||[]).map(w=>el("p",{class:"tag warn"}, w))),
    sec("Decisions",
      (t.decisions||[]).length ? decisionList(t.decisions, false) : el("p",{class:"muted small"},"No decisions recorded for this ticket yet.")),
    sec("Runs", t.runs.length ? el("div",{class:"scrollx"}, runs) : el("p",{class:"muted small"},"No runs yet.")),
    sec(`Handoffs (${t.handoffs.length})`,
      ...t.handoffs.map((h,i)=>el("details",{open:i===t.handoffs.length-1}, el("summary",{}, h.name), mdView(h.text)))),
    sec("Cost", el("div",{class:"tags"}, el("span",{class:"tag"}, money(t.cost)))),
    sec("Code",
      el("div",{class:"tags"}, t.branch?el("span",{class:"tag"}, t.branch):el("span",{class:"muted small"},"No branch yet."), t.pr?prLink(t.pr,"pull request"):null),
      ...((t.resolutions||[]).length ? [el("h3",{},"Merge conflicts"), el("ul",{}, ...t.resolutions.map(r=>el("li",{}, r.text)))] : [])),
    sec("Ticket header", dl, front ? el("pre",{}, cleanTicketText(front)) : null)].filter(Boolean);
}

async function openTicket(project, id, {details=false}={}){
  const opener = document.activeElement;
  state.drawer = {project, id};
  const base = `/api/projects/${project}/tickets/${id}`;
  let t, snap = null;
  try{
    [t, snap] = await Promise.all([api(base),
      api("/api/queue?project="+encodeURIComponent(project)).then(d=>d.queue||null, ()=>null)]);
  }catch(e){  // a broken ticket file (422) is explained in the view, with its fix
    fill($("#dBody"), el("p",{class:"why",role:"alert"}, `koi cannot read this ticket: ${e.message}`), el("p",{class:"muted small"}, `${id} · ${project}`));
    openSheet("Ticket not available", opener);
    return;
  }
  const [, body] = splitFront(t.text);
  const gate = ticketGate(t), need = [gate, ...ticketNeed(t, base)].filter(Boolean);
  const proofBox = el("div",{}, el("p",{class:"muted small"},"Loading…"));
  const more = el("div",{});
  const fold = el("details",{class:"sec details",ontoggle:()=>{ if (fold.open && !more.childNodes.length) fill(more, ...ticketDetails(t, project)); }},
    el("summary",{},"Details"), more);
  fill($("#dBody"),
    el("p",{class:"why"}, ...whereSentence(t, snap)),
    el("p",{class:"about"}, ...mdInline(shortAbout(body) || "No description yet.")),
    requestedBy(t.requested_by),
    need.length ? sec("What it needs from you", ...need) : null,
    sec("Proof", proofBox),
    sec("Actions", ...ticketActions(t, project, base)),
    fold);
  if (details){ fold.open = true; fill(more, ...ticketDetails(t, project)); }
  openSheet(t.title, opener);
  loadProof(project, t.id, proofBox);
}
const PROOF_LINES = 60;
async function loadProof(project, id, box){
  const base = `/api/projects/${encodeURIComponent(project)}/tickets/${encodeURIComponent(id)}/proof`;
  let d; try{ d = await api(base); }catch(e){ box.replaceChildren(el("p",{class:"muted small"}, `Could not load the proof: ${e.message}`)); return; }
  const url = f=>`${base}/${encodeURIComponent(f.stored)}`;
  const link = (f, ...kids)=>el("a",{href:url(f),target:"_blank",rel:"noopener",title:f.name}, ...kids);
  const runs = d.runs.map((r,i)=>{  // no run numbers or roles here: those are in Details
    const images = r.files.filter(f=>f.kind==="image"), texts = r.files.filter(f=>f.kind!=="image");
    const body = [
      images.length ? el("div",{class:"shots"}, ...images.map(f=>link(f, el("img",{src:url(f),alt:f.name,loading:"lazy"})))) : null,
      ...texts.map(f=>{
        const pre = el("pre",{tabindex:0,"aria-label":f.name},"loading…");
        fetch(url(f)).then(async res=>{
          if (!res.ok) throw new Error(res.statusText);
          const lines = (await res.text()).replace(/\n$/,"").split("\n");
          const shown = lines.slice(0,PROOF_LINES).join("\n"), rest = lines.length>PROOF_LINES ? `[… ${lines.length-PROOF_LINES} more lines]` : "";
          if (!/\.md$/i.test(f.name)){ pre.textContent = shown + (rest && "\n"+rest); return; }
          const doc = mdView(shown);
          if (rest) doc.append(el("p",{class:"muted small"}, rest));
          doc.tabIndex = 0; doc.setAttribute("role","group"); doc.setAttribute("aria-label", f.name);
          pre.replaceWith(doc);
        }).catch(()=>{ pre.textContent = "Could not load this file."; });
        return el("div",{class:"prooffile"}, el("div",{class:"proofname"}, el("span",{}, f.name), link(f, "open")), pre);
      })];
    const when = fmtTime(r.at);
    return i===0 ? el("div",{}, el("p",{class:"muted small"}, when), ...body.filter(Boolean)) : el("details",{}, el("summary",{}, `Earlier proof, ${when}`), ...body.filter(Boolean));
  });
  const none = d.no_proof ? el("p",{}, el("span",{class:"tag warn"},"no proof"), " ", d.no_proof) : null;
  box.replaceChildren(...[none, ...runs].filter(Boolean));
  if (!none && !runs.length) box.append(el("p",{class:"muted small"},"No proof yet."));
}
async function openRun(project, r){
  const pre = el("pre",{style:"max-height:none"},"loading…");
  const from = state.drawer;  // opened from a ticket: offer the way back
  const back = from ? el("button",{type:"button",class:"ghost",onclick:()=>openTicket(from.project, from.id, {details:true})}, "← Back to the ticket") : null;
  fill($("#dBody"), back, el("div",{class:"tags"}, el("span",{class:"tag"}, r.outcome||r.status), el("span",{class:"tag"}, money(r.cost)), el("span",{class:"tag"}, `${r.turns||0} turns`), el("span",{class:"tag"}, `${r.input_tokens||0} in / ${r.output_tokens||0} out tokens`)), pre);
  openSheet(`Run ${r.id} · ${r.role} on ${r.ticket} · ${r.model}`);
  state.drawer = null;
  loadTranscript(project, r.id, pre, false);
  loadShots(project, r.id);
}
async function loadShots(project, id){
  let d; try{ d = await api(`/api/projects/${project}/runs/${id}/shots`); }catch(e){ return; }
  if (!d.files || !d.files.length || $("#dTitle").textContent.indexOf(`Run ${id} `)!==0) return;
  const url = f=>`/api/projects/${encodeURIComponent(project)}/runs/${id}/shots/${encodeURIComponent(f)}`;
  $("#dBody").append(el("h2",{style:"margin-top:14px"},"Screenshots"),
    el("div",{class:"shots"}, ...d.files.map(f=>el("a",{href:url(f),target:"_blank",rel:"noopener",title:f},
      el("img",{src:url(f),alt:f,loading:"lazy"})))));
}

// Decisions of a ticket (T-235): plain sentences. Text nodes only, never innerHTML.
function decisionList(list, withTicket){
  return el("ul",{class:"decfeed"}, ...list.map(d=>el("li",{},
    relEl(d.ts), " ",
    withTicket && d.ticket_id ? el("a",{href:"#",onclick:e=>{ e.preventDefault(); openTicket(d.project, d.ticket_id); }}, d.ticket_id) : null,
    withTicket && d.ticket_id ? " " : "",
    el("span",{class:"tag"}, d.kind), " ", ...timeNodes([d.choice, d.reason].filter(Boolean).join(" - ")),
    d.timing ? el("div",{class:"muted small"}, d.timing) : null)));
}
async function loadTranscript(project, id, pre, follow){
  try{ const t = await api(`/api/projects/${project}/runs/${id}/transcript`); pre.textContent = t.text || "(nothing yet)"; if(follow) pre.scrollTop = pre.scrollHeight; }
  catch(e){ pre.textContent = e.message; }
}
