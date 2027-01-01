// ---- Ticket view: title, a short description, one sentence on where it is and why it waits,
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
  if (t.status==="needs_human"){
    const why = t.blocked && t.blocked.reason;
    return why ? mdInline("It stopped and waits for you: "+clip(why, 200)) : ["It stopped and waits for you."];
  }
  if (t.status==="split") return [t.split_sentence];
  if (t.status==="dropped") return [t.dropped];
  if (t.status==="done" || t.status==="paused" || t.status==="failed") return nextStepText(t);
  if (t.run) return [`The ${t.run.role} is working on it now.`];
  const at = t.column || t.status;
  if (t.work) return [`${stageLabel(at)}: ${workText(t.work)}.`];
  const q = queueEntry(snap, t.id);
  if (q){
    const stage = stageLabel(at);
    if (q.list==="running") return [`${stage}: koi is working on it now.`];
    const r = (q.entry.reasons||[])[0], held = q.list==="next" && t.wait && t.wait.why;  // a limit slows what is next
    if (q.list==="next" && !held) return [`${stage}: ${t.back_note || "it starts when an agent is free"}.`];
    const why = held || (q.list==="merge" ? q.entry.text || "it is in line to be merged" : r && qText(r));
    if (why) return timeNodes(`${stage}, waiting: ${clip(String(why).replace(/\.$/,""), 200)}.`);
  }
  return t.back_note ? `${stageLabel(at)}: ${t.back_note}.` : nextStepText(t);
}

// Stage steps under the title: the workflow's stages, then Done. None for a ticket outside them (backlog, paused, waiting for you).
function stageTrail(columns, status){
  const work = workStages(columns), steps = [...work, {id:"done", title:"Done"}];
  const at = steps.findIndex(c=>c.id===status), done = status==="done";
  if (!work.length || at<0) return null;
  return el("ol",{class:"stagesteps","aria-label":"Stages"}, ...steps.map((c,i)=>el("li",
    {class:[i<at||done?"d":"", i===at?"n":""].join(" ").trim()||null, "aria-current":i===at?"step":null},
    c.title, i<at ? el("span",{class:"sr"}, ", done") : null)));
}

// The answer field of a ticket that stopped (needs_human).
function ticketNeed(t, base){
  if (!t.blocked) return [];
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
    el("p",{class:"muted small"}, b.then),
    el("label",{for:"blockedAnswer"},"Your answer"), ans,
    el("div",{class:"row"}, el("button",{type:"button",class:"fit primary",onclick:send},"Send answer & continue")))];
}

// The action that fits the state comes first; the rest stay quiet. A successful action redraws the view.
function ticketActions(t, project, base){
  const run = async (verb, body)=>{ if (await act(`${base}/${verb}`, body)) openTicket(project, t.id); };
  const note = el("input",{placeholder:"optional note for the agents","aria-label":"Note for the agents"});
  const button = (label, onclick)=>el("button",{type:"button",class:"fit ghost",onclick}, label);
  const retry = button("Retry", ()=>run("retry",{note:note.value}));
  const pause = t.status==="paused" ? button("Resume", ()=>run("resume")) : button("Pause", ()=>run("pause"));
  const done = button("Mark done", ()=>{ if (confirm("Mark this ticket done?")) run("done"); });
  const list = t.status==="done" ? [retry] : t.status==="dropped" ? [button("Undrop", ()=>run("undrop"))]
    : t.status==="paused" ? [pause, retry, done]
    : t.status==="needs_human" || t.status==="failed" ? [retry, done, pause]
    : [pause, retry, done];
  if (!t.blocked && !t.gate && t.status!=="done" && t.status!=="dropped") list[0].className = "fit primary";
  let prio = null;
  if (t.status==="backlog" || t.status==="planned"){
    const sel = prioSelect("Ticket priority", t.priority);
    prio = el("div",{class:"row"}, sel, button("Set priority", ()=>run("priority",{priority:Number(sel.value)})));
  }
  const bug = (t.kind||"feature")!=="bug" ? button("Mark as bug", ()=>run("kind",{kind:"bug"})) : null;
  const drop = t.status==="done" || t.status==="dropped" ? null : dropForm(t, run);
  return [t.status==="dropped" ? null : note, el("div",{class:"row acts"}, ...list, bug), prio, drop];
}

// Details: the rest of what koi knows about the ticket.
function ticketDetails(t, project){
  const [front, body] = splitFront(t.text);
  const runs = el("table",{}, el("tbody",{}, ...t.runs.map(r=>el("tr",{}, el("td",{}, r.role), el("td",{}, r.model+(r.effort&&r.effort!=="default"?`, ${r.effort} effort`:""), r.model_reason?el("div",{class:"muted small"},r.model_reason):null), el("td",{}, r.outcome||r.status), el("td",{}, money(r.cost)), el("td",{}, el("button",{type:"button",class:"ghost","aria-label":`what run ${r.id} did`,onclick:()=>openRun(project,r)}, r.status==="running" ? "watch live" : "what it did"))))));
  const dl = el("dl",{class:"muted small"}, ...[["Ticket id",t.id],["Project",project],["Stage",stageLabel(t.column || t.status)],...ticketSummaryItems(t).filter(i=>i[2]!=="status").map(i=>[i[0],i[1]])]
    .flatMap(([k,v])=>[el("dt",{},k), el("dd",{}, v)]));
  return [
    sec("Full text", body ? mdView(body) : el("p",{class:"muted"},"No description yet."), t.split_summary ? el("p",{class:"muted"}, t.split_summary) : null),
    sec("Status",
      el("div",{class:"tags"}, el("span",{class:"pill "+(t.column || t.status)}, stageLabel(t.column || t.status)),
        t.back_note ? el("span",{class:"tag"}, t.back_note) : null, el("span",{class:"tag"}, t.kind||"feature"), t.complexity?el("span",{class:"tag"},t.complexity):null, t.risk==="sensitive"?el("span",{class:"tag warn"},"sensitive"):null, prioTag(t)),
      t.risk_text ? el("p",{class:"muted"}, t.risk_text) : null,
      ...Object.entries(t.shares_with||{}).map(([o,f])=>el("p",{class:"muted"}, `shares ${f.join(", ")} with ${o} (will merge)`)),
      ...(t.warnings||[]).map(w=>el("p",{class:"tag warn"}, w))),
    sec("Decisions",
      (t.decisions||[]).length ? decisionList(t.decisions) : el("p",{class:"muted small"},"No decisions recorded for this ticket yet.")),
    sec("Runs", ticketTimes(t.times), t.runs.length ? el("div",{class:"scrollx"}, runs) : el("p",{class:"muted small"},"No runs yet.")),
    sec(`Handoffs (${t.handoffs.length})`,
      ...t.handoffs.map((h,i)=>el("details",{open:i===t.handoffs.length-1}, el("summary",{}, h.name), mdView(h.text)))),
    sec("Cost", el("div",{class:"tags"}, el("span",{class:"tag"}, money(t.cost)))),
    sec("Code",
      el("div",{class:"tags"}, t.branch?el("span",{class:"tag"}, t.branch):el("span",{class:"muted small"},"No branch yet."), t.pr?prLink(t.pr,"pull request"):null),
      ...((t.resolutions||[]).length ? [el("h3",{},"Merge conflicts"), el("ul",{}, ...t.resolutions.map(r=>el("li",{}, r.text)))] : [])),
    sec("Ticket header", dl, front ? el("details",{}, el("summary",{},"The ticket file's header, as stored"), el("pre",{}, cleanTicketText(front))) : null)].filter(Boolean);
}

async function openTicket(project, id, {details=false}={}){
  const opener = document.activeElement;
  state.drawer = {project, id};
  const base = `/api/projects/${project}/tickets/${id}`;
  let t, snap = null, board = state.project && state.project.name===project ? state.project : null;
  try{
    [t, snap, board] = await Promise.all([api(base),
      api("/api/queue?project="+encodeURIComponent(project)).then(d=>d.queue||null, ()=>null),
      board || api(`/api/projects/${encodeURIComponent(project)}`).catch(()=>null)]);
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
    stageTrail(board && board.columns, t.column || t.status),
    el("p",{class:"why"}, ...whereSentence(t, snap)),
    el("p",{class:"about"}, ...mdInline(shortAbout(body) || "No description yet.")),
    requestedBy(t.requested_by),
    watchButton(project, t.run),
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
    const when = fmtTime(r.at) + (r.left_out ? `, ${r.left_out}` : "");
    return i===0 ? el("div",{}, el("p",{class:"muted small"}, when), ...body.filter(Boolean)) : el("details",{}, el("summary",{}, `Earlier proof, ${when}`), ...body.filter(Boolean));
  });
  const none = d.no_proof ? el("p",{}, el("span",{class:"tag warn"},"no proof"), " ", d.no_proof) : null;
  box.replaceChildren(...[none, ...runs].filter(Boolean));
  if (!none && !runs.length) box.append(el("p",{class:"muted small"},"No proof yet."));
}
// Decisions of a ticket: plain sentences. Text nodes only, never innerHTML.
function decisionList(list){
  return el("ul",{class:"decfeed"}, ...list.map(d=>el("li",{},
    relEl(d.ts), " ",
    el("span",{class:"tag"}, d.kind), " ", ...timeNodes([d.choice, d.reason].filter(Boolean).join(" - ")),
    d.timing ? el("div",{class:"muted small"}, d.timing) : null)));
}
