async function openTicket(project, id){
  state.drawer = {project, id};
  let t; try{ t = await api(`/api/projects/${project}/tickets/${id}`); }catch(e){ toast(e.message,true); return; }
  const note = el("input",{placeholder:"optional note for the agents"});
  const actions = el("div",{class:"row"},
    note,
    el("button",{class:"fit",onclick:()=>act(`/api/projects/${project}/tickets/${id}/retry`,{note:note.value})},"Retry"),
    t.status==="paused" ? el("button",{class:"fit",onclick:()=>act(`/api/projects/${project}/tickets/${id}/resume`)},"Resume")
                        : el("button",{class:"fit",onclick:()=>act(`/api/projects/${project}/tickets/${id}/pause`)},"Pause"),
    el("button",{class:"fit",onclick:()=>act(`/api/projects/${project}/tickets/${id}/done`)},"Mark done"));
  const asked = ticketQuestions(t), gate = ticketGate(t);
  let blocked = null;
  if (t.waiting_since && asked && t.blocked.reason.startsWith("planner has questions")){  // the planner's own questions hold it
    blocked = el("div",{class:"blocked"},
      el("h2",{},"Needs your decision"),
      el("p",{}, ...sinceNodes("This ticket waits for your answer since ", t.waiting_since), ". It goes back to planning when every question that waits is answered."),
      asked);
  } else if (t.blocked){
    const b = t.blocked, base = `/api/projects/${project}/tickets/${id}`;
    const ans = el("textarea",{id:"blockedAnswer","aria-label":"Your answer",placeholder:"Your answer to the agents"});
    const send = async ()=>{
      if (!ans.value.trim()) return toast("Write your answer first.", true);
      if (await act(`${base}/retry`,{note:ans.value})) closeDrawer();
    };
    ans.addEventListener("keydown", e=>{ if (e.key==="Enter" && (e.ctrlKey||e.metaKey)) send(); });
    blocked = el("div",{class:"blocked"},
      el("h2",{},"Needs your decision"),
      b.reason ? el("p",{}, b.reason) : null,
      b.questions.length ? el("ul",{}, ...b.questions.map(q=>el("li",{}, q))) : null,
      el("p",{class:"muted"}, `Your answer goes to the agents as a note and the ticket continues from ${b.return_to||"planned"}.`),
      el("label",{for:"blockedAnswer"},"Your answer"), ans,
      el("div",{class:"row"},
        el("button",{class:"fit",onclick:send},"Send answer & continue"),
        el("button",{class:"fit ghost",onclick:async()=>{ if (confirm("Mark this ticket done without answering?") && await act(`${base}/done`)) closeDrawer(); }},"Mark done")));
  }
  let kindRow = null;
  if ((t.kind||"feature")!=="bug"){
    kindRow = el("div",{class:"row"}, el("button",{class:"fit ghost",onclick:()=>act(`/api/projects/${project}/tickets/${id}/kind`,{kind:"bug"})},"Mark as bug"));
  }
  let prio = null;
  if (t.status==="backlog" || t.status==="planned"){
    const sel = prioSelect("Ticket priority", t.priority);
    prio = el("div",{class:"row"}, sel, el("button",{class:"fit",onclick:()=>act(`/api/projects/${project}/tickets/${id}/priority`,{priority:Number(sel.value)})},"Set priority"));
  }
  const runs = el("table",{}, el("tbody",{}, ...t.runs.map(r=>el("tr",{}, el("td",{}, r.role), el("td",{}, r.model+(r.effort&&r.effort!=="default"?`, ${r.effort} effort`:""), r.model_reason?el("div",{class:"muted small"},r.model_reason):null), el("td",{}, r.outcome||r.status), el("td",{}, money(r.cost)), el("td",{}, el("button",{class:"ghost",onclick:()=>openRun(project,r)},"transcript"))))));
  const [front, body] = splitFront(t.text);
  const ownAsked = blocked && blocked.contains(asked) ? null : asked;
  const needs = gate && !(blocked||asked||prio||kindRow) ? [el("p",{class:"muted"},"Your OK: see the top of this view.")] : (blocked||asked||prio||kindRow) ? [blocked, ownAsked, prio, kindRow] : [el("p",{class:"muted"},"Nothing: no decision is waiting for you.")];
  const tr = t.runs.length ? el("div",{class:"scrollx"}, runs) : el("p",{class:"muted small"},"No runs yet.");
  const proofBox = el("div",{}, el("p",{class:"muted small"},"Loading…"));
  const dl = el("dl",{class:"muted small"}, ...[["Ticket id",t.id],["Project",project],["Status key",t.status],...ticketSummaryItems(t).filter(i=>i[2]!=="status").map(i=>[i[0],i[1]])]
    .flatMap(([k,v])=>[el("dt",{},k), el("dd",{}, v)]));
  fill($("#dBody"),
    gate ? sec("Waits for your OK", gate) : null,
    sec("What and why", body ? el("pre",{}, body) : el("p",{class:"muted"},"No description yet."), t.split_summary ? el("p",{class:"muted"}, t.split_summary) : null, requestedBy(t.requested_by)),
    sec("Status and next step",
      el("div",{class:"tags"}, el("span",{class:"pill "+t.status}, t.status), el("span",{class:"tag"}, t.kind||"feature"), t.complexity?el("span",{class:"tag"},t.complexity):null, t.risk==="sensitive"?el("span",{class:"tag warn"},"sensitive"):null, prioTag(t)),
      el("p",{}, gate ? "It waits for your OK (see above)." : nextStepText(t)),
      ...Object.entries(t.shares_with||{}).map(([o,f])=>el("p",{class:"muted"}, `shares ${f.join(", ")} with ${o} (will merge)`)),
      ...(t.warnings||[]).map(w=>el("p",{class:"tag warn"}, w)),
      actions),
    sec("What it needs from me", ...needs),
    sec("Proof", proofBox),
    sec("History and decisions",
      (t.decisions||[]).length ? decisionList(t.decisions, false) : el("p",{class:"muted small"},"No decisions recorded for this ticket yet.")),
    sec("Cost", el("div",{class:"tags"}, el("span",{class:"tag"}, money(t.cost)))),
    sec("Code",
      el("div",{class:"tags"}, t.branch?el("span",{class:"tag"}, t.branch):el("span",{class:"muted small"},"No branch yet."), t.pr?prLink(t.pr,"pull request"):null),
      ...((t.resolutions||[]).length ? [el("h3",{},"Merge conflicts"), el("ul",{}, ...t.resolutions.map(r=>el("li",{}, r.text)))] : []),
      el("h3",{},"Runs"), tr,
      el("h3",{},`Handoffs (${t.handoffs.length})`),
      ...t.handoffs.map((h,i)=>el("details",{open:i===t.handoffs.length-1}, el("summary",{}, h.name), el("pre",{}, h.text)))),
    el("details",{class:"sec details"}, el("summary",{},"Details"), dl, front ? el("pre",{}, cleanTicketText(front)) : null));
  openSheet(`${t.id} · ${t.title}`);
  loadProof(project, t.id, proofBox);
}
const PROOF_LINES = 60;
async function loadProof(project, id, box){
  const base = `/api/projects/${encodeURIComponent(project)}/tickets/${encodeURIComponent(id)}/proof`;
  let d; try{ d = await api(base); }catch(e){ box.replaceChildren(el("p",{class:"muted small"}, `Could not load the proof: ${e.message}`)); return; }
  const url = f=>`${base}/${encodeURIComponent(f.stored)}`;
  const link = (f, ...kids)=>el("a",{href:url(f),target:"_blank",rel:"noopener",title:f.name}, ...kids);
  const runs = d.runs.map((r,i)=>{
    const images = r.files.filter(f=>f.kind==="image"), texts = r.files.filter(f=>f.kind!=="image");
    const body = [
      images.length ? el("div",{class:"shots"}, ...images.map(f=>link(f, el("img",{src:url(f),alt:f.name,loading:"lazy"})))) : null,
      ...texts.map(f=>{
        const pre = el("pre",{tabindex:0,"aria-label":f.name},"loading…");
        fetch(url(f)).then(async res=>{
          if (!res.ok) throw new Error(res.statusText);
          const lines = (await res.text()).replace(/\n$/,"").split("\n");
          pre.textContent = lines.slice(0,PROOF_LINES).join("\n") + (lines.length>PROOF_LINES ? `\n[… ${lines.length-PROOF_LINES} more lines]` : "");
        }).catch(()=>{ pre.textContent = "Could not load this file."; });
        return el("div",{class:"prooffile"}, el("div",{class:"proofname"}, el("span",{}, f.name), link(f, "open")), pre);
      })];
    const title = `run ${r.run} · ${r.role} · ${fmtTime(r.at)}`;
    return i===0 ? el("div",{}, el("h3",{}, title), ...body.filter(Boolean)) : el("details",{}, el("summary",{}, title), ...body.filter(Boolean));
  });
  const none = d.no_proof ? el("p",{}, el("span",{class:"tag warn"},"no proof"), " ", d.no_proof) : null;
  box.replaceChildren(...[none, ...runs].filter(Boolean));
  if (!none && !runs.length) box.append(el("p",{class:"muted small"},"No proof yet."));
}
async function renderHistory(name){
  let h; try{ h = await api(`/api/projects/${name}/history`); }catch(e){ return; }
  const box = $("#tab-history");
  if (state.seenFor!==name){ state.seenFor=name; state.seenCommits=null; }
  const first = state.seenCommits==null; const seenSet = state.seenCommits || new Set();
  const info = el("div",{class:"tags",style:"margin-bottom:8px"},
    el("span",{class:"tag"}, h.source==="git" ? "live" : (h.updated ? el("span",{}, "updated ", relEl(h.updated)) : "no snapshot")),
    ...(h.work&&h.work.ahead!=null ? [el("span",{class:"tag"}, `${h.work.branch}: ${h.work.ahead} ahead / ${h.work.behind} behind ${h.work.release}`)] : []),
    ...(h.inflight||[]).map(b=>el("span",{class:"tag"}, `${b.name} @ ${b.sha.slice(0,7)}`)),
    ...(h.tags||[]).slice(-8).map(t=>el("span",{class:"tag"}, `🏷 ${t.name}`)));
  const warn = h.note ? el("div",{class:"empty"}, h.note) : null;
  if (!h.commits.length){ box.replaceChildren(...[info, emptyState(h.note || "No commits yet.", true)].slice(h.source==="none"?1:0)); state.seenCommits=seenSet; return; }
  const tr = [];
  for (const c of h.commits){
    const fresh = !first && !seenSet.has(c.sha); seenSet.add(c.sha);
    tr.push(el("tr",{class:fresh?"fresh":"",tabindex:0,role:"button",onclick:()=>openCommit(name,c.sha),onkeydown:e=>{if(e.key==="Enter")openCommit(name,c.sha);}},
      el("td",{}, c.short), el("td",{}, c.subject, ...c.refs.map(r=>el("span",{class:"tag",style:"margin-left:6px"}, r))),
      el("td",{}, c.author), el("td",{}, relEl(c.ts))));
  }
  state.seenCommits = seenSet;
  box.replaceChildren(info, ...(warn?[warn]:[]), rowsTable(["commit","message","author","age"], tr, "Commits"));
}
async function openCommit(project, sha){
  let c; try{ c = await api(`/api/projects/${project}/commits/${sha}`); }catch(e){ toast(e.message,true); return; }
  $("#dBody").replaceChildren(el("div",{class:"tags"}, el("span",{class:"tag"}, c.author), el("span",{class:"tag"}, fmtTime(c.ts)), ...c.refs.map(r=>el("span",{class:"tag"}, r))),
    el("pre",{style:"max-height:none"}, c.message), el("h2",{style:"margin-top:18px"},"Changed files"), el("pre",{style:"max-height:none"}, c.stat));
  state.drawer = null; openSheet(`${c.short} · ${c.message.split("\n")[0]}`);
}
async function openRun(project, r){
  const pre = el("pre",{style:"max-height:none"},"loading…");
  $("#dBody").replaceChildren(el("div",{class:"tags"}, el("span",{class:"tag"}, r.outcome||r.status), el("span",{class:"tag"}, money(r.cost)), el("span",{class:"tag"}, `${r.turns||0} turns`), el("span",{class:"tag"}, `${r.input_tokens||0} in / ${r.output_tokens||0} out tokens`)), pre);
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

// ---- Overhead panel (Runs tab, last 7 days) from /api/projects/<n>/overhead; hidden when there is no data.
// Fetched only while the Runs tab is open, and at most once a minute per project (the page re-renders every 4 s).
const OH = {name:null, at:0};
async function loadOverhead(name){
  const box = $("#overheadPanel");
  if (OH.name===name && Date.now()-OH.at < 60000) return;
  if (OH.name!==name) box.hidden = true;  // don't show the previous project's numbers meanwhile
  OH.name = name; OH.at = Date.now();
  let d; try{ d = await api(`/api/projects/${name}/overhead`); }catch(e){ box.hidden = true; return; }
  const s = d.summary;
  if (name!==state.selected) return;
  if (!s){ box.hidden = true; return; }
  const o = d.report.overlap;
  fill(box, el("h2",{},"Multi-agent overhead, last 7 days"),
    s.reread_share==null ? null : el("div",{class:"ohmeter"}, el("span",{class:"muted small"},"Re-read share"), miniMeter(s.reread_share, "re-read share of input tokens")),
    el("div",{class:"tags"},
      el("span",{class:"tag"}, `${s.tickets} tickets · ${s.runs} runs`),
      el("span",{class:"tag"}, `${s.tokens} tokens`),
      el("span",{class:"tag"}, money(s.cost)),
      el("span",{class:"tag"}, `split ${money(s.split_cost)} vs unsplit ${money(s.unsplit_cost)}`),
      el("span",{class:"tag"}, `re-read ${s.reread_share==null?"n/a":Math.round(s.reread_share*100)+"%"}`),
      el("span",{class:"tag"}, `${o.pairs.length} overlapping pair(s), ${o.conflicts} conflict(s)`),
      d.report.resolver ? el("span",{class:"tag"}, `resolver ${money(d.report.resolver.weekly_cost)}, ${d.report.resolver.redone_resolutions} redone`) : null),
    el("div",{class:"muted small"},"Free to compute (no AI). Re-read = cache-read share of input tokens. Details: koi cost --overhead."));
  box.hidden = false;
}

// ---- Models tab: learned scores from /api/projects/<n>/models (read only).
async function loadModels(){
  const pane = $("#tab-models"); if (!state.selected) return;
  let d; try{ d = await api(`/api/projects/${state.selected}/models`); }catch(e){ pane.replaceChildren(el("div",{class:"empty"},"Can't load model scores: "+e.message)); return; }
  if (!d.rows.length){ pane.replaceChildren(emptyState("No data yet: scores appear once agent runs have been judged.")); return; }
  const min = d.min_samples;
  const unused = d.rows.filter(r=>!r.judged).length;
  const rows = state.modelsShowUnused ? d.rows : d.rows.filter(r=>r.judged>0);
  const cb = el("input",{type:"checkbox",onchange:e=>{state.modelsShowUnused=e.target.checked; loadModels();}}); cb.checked = !!state.modelsShowUnused;
  const intro = el("div",{},
    el("p",{class:"muted small"},"A run is \"judged\" when a reviewer or tester gave a verdict on it. Only judged runs count towards a model's score."+(min?` A model needs at least ${min} judged runs before koi trusts its score.`:"")),
    el("label",{class:"small"}, cb, ` show unused (${unused} rows with no judged runs hidden by default)`));
  const pct = x=> x==null ? "-" : Math.round(x*100)+"%";
  const scores = rowsTable(["role","tool","model","complexity","risk","runs (judged/total)","success","avg cost","avg tokens"],
    rows.map(r=>el("tr",{}, el("td",{},r.role), el("td",{},r.tool), el("td",{},r.model), el("td",{},r.complexity||"-"), el("td",{},r.risk||"-"),
      el("td",{},r.judged<min ? `${r.judged} of ${min} judged runs needed (too few samples; ${r.total} total)` : `${r.judged}/${r.total}`), el("td",{},r.success_rate==null?pct(r.success_rate):miniMeter(r.success_rate, `success rate of ${r.model} for ${r.role}`)), el("td",{},r.avg_cost==null?"-":money(r.avg_cost)), el("td",{},r.avg_tokens==null?"-":r.avg_tokens))), "Model scores", "No judged runs yet. Tick \"show unused\" to see every row.");
  const picks = rowsTable(["role","complexity","risk","would pick now","effort","why"],
    d.picks.map(p=>el("tr",{}, el("td",{},p.role), el("td",{},p.complexity||"-"), el("td",{},p.risk||"-"), el("td",{},p.model), el("td",{},p.effort||"-"), el("td",{},p.reason))), "Models koi would pick now", "No picks yet.");
  pane.replaceChildren(el("h2",{},"Scores"), intro, scores, el("h2",{style:"margin-top:18px"},"Would pick now"), picks, ...effortNodes(d.effort, pct));
}
// Success, sent-back runs, cost and tokens per thinking effort level, with koi's suggestions (T-393).
function effortNodes(e, pct){
  const rows = e.rows.filter(r=>state.modelsShowUnused||r.judged);
  const out = [el("h2",{style:"margin-top:18px"},"Thinking effort"),
    el("p",{class:"muted small"},"Last 90 days. \"default\" is Claude's own level. \"Sent back\" counts runs that a later stage refused. Change a level under Settings, models.effort.")];
  if (e.suggestions.length) out.push(el("ul",{}, ...e.suggestions.map(s=>el("li",{}, `${s.reason}. Suggested: `, el("code",{},`${s.key} = ${s.value}`)))));
  out.push(rowsTable(["role","size","risk","model","effort","runs (judged/total)","success","sent back","avg cost","avg tokens"],
    rows.map(r=>el("tr",{}, el("td",{},r.role), el("td",{},r.size||"-"), el("td",{},r.risk), el("td",{},r.model), el("td",{},r.effort), el("td",{},`${r.judged}/${r.total}`),
      el("td",{},pct(r.success_rate)), el("td",{},r.sent_back), el("td",{},r.avg_cost==null?"-":money(r.avg_cost)), el("td",{},r.avg_tokens==null?"-":r.avg_tokens))), "Thinking effort", "No judged runs yet."));
  return out;
}

// ---- Maintenance tab: every routine from /api/projects/<n>/jobs (routines.overview), "Run now" posts to .../jobs/<name>/run.
const CHIP_CLASS = {ok:"ok", off:"", failing:"bad", "never ran":"warn", overdue:"warn"};
async function loadMaintenance(msg){
  const pane = $("#tab-maintenance"); if (!state.selected) return;
  let d; try{ d = await api(`/api/projects/${state.selected}/jobs`); }catch(e){ pane.replaceChildren(el("div",{class:"empty"},"Can't load routines: "+e.message)); return; }
  if (!d.jobs.length){ pane.replaceChildren(emptyState("No routines to show (or the repository is not visible from here).", true)); return; }
  const cards = d.jobs.map(j=>{
    const chip = j.chip || (j.enabled ? "ok" : "off");
    const run = j.runnable ? el("button",{class:"fit",disabled:!j.enabled||j.running,onclick:async()=>{
      if (!confirm(`Run "${j.title||j.name}" now?`)) return;
      run.disabled = true; run.textContent = "Running...";
      try{ const r = await api(`/api/projects/${state.selected}/jobs/${encodeURIComponent(j.name)}/run`, {}); loadMaintenance(r.message||"done"); }
      catch(e){ loadMaintenance("Not run: "+e.message); }
    }},"Run now") : null;
    const next = !j.enabled ? "-" : j.running ? "running now" : (j.next_run ? `${fmtTime(j.next_run)} (${relTime(j.next_run)})` : "-");
    const line = (k,v)=>el("div",{class:"mrow"}, el("span",{class:"muted small"},k), el("span",{},v));
    const why = j.reason ? el("div",{class:"small muted"}, j.reason, j.setting ? [" · setting ", el("a",{href:"#",onclick:ev=>{ ev.preventDefault(); openSettingsFor(j.setting); }}, j.setting)] : "") : null;
    return el("li",{class:"mcard"},
      el("div",{class:"mhead"}, el("strong",{title:j.name}, j.title||j.name), el("span",{class:"tag "+(CHIP_CLASS[chip]||"")}, chip), run),
      el("div",{class:"small muted"}, j.schedule||""), why,
      line("Last run", j.last_run ? relEl(j.last_run) : "never"), line("Next run", next),
      j.last_ok===false && j.last_error ? el("div",{class:"mfail small"}, "Error: "+j.last_error)
        : j.last_result ? line("Result", j.last_result) : null);
  });
  pane.replaceChildren(el("p",{class:"muted small"},"Everything koi does by itself, with no AI tokens. \"Run now\" appears only where it is safe."),
    msg ? el("p",{role:"status"},msg) : "", el("ul",{class:"mlist"}, ...cards));
}

// ---- Settings tab: schema + values from /api/settings and /api/projects/<n>/settings. Secrets are write-only.
const SET = {saved:null, overriding:new Set(), showAll:false, scope:null, data:null, errors:{}, restart:new Set(), cmd:"koi down && koi up"};
const setUrl = scope => scope==="global" ? "/api/settings" : `/api/projects/${scope}/settings`;
function setScopeNow(){
  const projects = (state.overview&&state.overview.projects||[]).map(p=>p.name);
  if (!SET.scope || (SET.scope!=="global" && !projects.includes(SET.scope))) SET.scope = projects.includes(state.selected)?state.selected:"global";
  return SET.scope;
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
