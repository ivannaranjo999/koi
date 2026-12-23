function renderDeps(name, d){
  const box = $("#tab-deps"); const g = d.deps; const keep = box.querySelector(".dg"); const keepLeft = keep ? keep.scrollLeft : 0;
  box.replaceChildren();
  if (!g.nodes.length){ box.append(emptyState("No tickets yet.")); return; }
  const cp = g.critical_path;
  const nDone = g.nodes.filter(n=>n.status==="done").length;
  const cb = el("input",{type:"checkbox",id:"depsShowDone",onchange:e=>{state.depsShowDone=e.target.checked; renderDeps(name,d);}}); cb.checked = !!state.depsShowDone;
  box.append(el("label",{class:"small",style:"display:block;margin-bottom:8px"}, cb, ` show done tickets (${nDone} hidden by default)`));
  box.append(el("p",{}, cp.length ? `Longest chain of tickets that must finish one after another: ${cp.join(" → ")} (${cp.length} ticket${cp.length===1?"":"s"}; size ${g.critical_effort} of ${g.total_effort} in total, where small=1, medium=2, large=4).` : "Nothing open, so no chain of waiting tickets."));
  if (g.cycles.length) box.append(el("p",{class:"tag warn"}, "Dependency cycle: " + g.cycles.map(c=>c.join(" ↔ ")).join("; ") + " (left out of the path)"));
  const miss = g.nodes.filter(n=>n.missing.length);
  if (miss.length) box.append(el("p",{class:"tag warn"}, "Unknown dependencies: " + miss.map(n=>`${n.id} → ${n.missing.join(", ")}`).join("; ")));
  if (!g.nodes.some(n=>n.depends_on.length || n.missing.length)) box.append(el("p",{class:"muted small"},"No ticket depends on another one."));
  const cols = new Map();
  for (const n of g.nodes){ if (n.status==="done" && !state.depsShowDone) continue; const k = n.level===null ? "cycle" : n.level; if (!cols.has(k)) cols.set(k, []); cols.get(k).push(n); }
  const keys = [...cols.keys()].sort((a,b)=> a==="cycle" ? 1 : b==="cycle" ? -1 : a-b);
  const grid = el("div",{class:"dg"});
  for (const k of keys){
    const col = el("div",{class:"col"}, el("h4",{}, k==="cycle" ? "In a cycle" : k===0 ? "Start (no dependencies)" : `After level ${k-1}`, el("span",{}, String(cols.get(k).length))));
    for (const n of cols.get(k)){
      const open = ()=>openTicket(name, n.id);
      col.append(el("div",{class:"tk"+(n.on_critical?" crit":"")+(n.status==="done"?" done":""),tabindex:0,role:"button",onclick:open,onkeydown:e=>{if(e.key==="Enter")open();}},
        el("div",{class:"id"}, n.id),
        el("div",{class:"t"}, n.title),
        el("div",{class:"tags"},
          n.on_critical ? el("span",{class:"tag crit"}, "critical") : null,
          el("span",{class:"tag"}, n.status),
          n.complexity ? el("span",{class:"tag"}, n.complexity) : null),
        n.blocked_by.length ? el("div",{class:"needs"}, "needs: " + n.blocked_by.join(", ")) : null));
    }
    grid.append(col);
  }
  box.append(grid); grid.scrollLeft = keepLeft;
}
// Queue (T-332): why tickets run or wait, from /api/queue. Text nodes only (server text is never parsed as markup).
// Known codes get nicer titles/icons; any other code renders with a generic icon and the reason's own text.
const Q_CODES = {paused:["⏸","Paused"], usage_gate:["⏳","Paused for usage"], docker_gate:["🐳","Docker is down"], no_slot:["🚦","All agent slots busy"], role_limit:["👥","Role limit reached"], depends_on:["🔗","Waiting on other tickets"], plan_ahead:["📋","Enough planned ahead"], same_files:["📄","Same files in use"], wip_full:["📦","Merging is full"], check_waiting:["🧪","Waiting for its full check"]};
const Q_MERGE_RULE = "Order: what lands, merges or is checked now, then ready merges, then waiting checks; in each group bug fixes first, then priority, then ticket number. A merge with a conflict goes after clean ones.";
const Q_RULE = "Order: bug fixes first, then priority, then closer to done, then fewer overlapping files, then ticket number.";
const Q_PART = {bug:"bug fix", priority:"priority", depth:"closeness to done", overlap:"overlapping files", number:"ticket number"};
function qInfo(code, r){ const k = Q_CODES[code]; return {icon: k ? k[0] : ((r && r.icon) || "•"), title: k ? k[1] : ((r && r.title) || code)}; }
function qText(r){ return (r && (r.text || r.code)) || ""; }
function qNowSentence(now){
  now = now || {}; const used = now.agents_used || 0;
  if (now.limit) return qText(now.limit);  // T-377: the one headline, same text as koi status
  let t = now.agents_max!=null ? `${used} of ${now.agents_max} agents in use` : `${used} agent${used===1?"":"s"} in use`;
  return t;
}
function qWork(now){  // what runs without AI, counted apart from the agents: "1 check, 2 merges" (T-441)
  return Object.entries((now||{}).work||{}).map(([k,n])=>`${n} ${k.replace(/_/g," ")}${n===1?"":/(s|sh|ch|x)$/.test(k)?"es":"s"}`).join(", ");
}
function qDetail(e){
  const kids = [el("p",{class:"muted small"}, Q_RULE)];
  const key = e.key || {}, parts = Object.keys(key).map(k=>`${Q_PART[k]||k}: ${key[k]}`);
  if (parts.length) kids.push(el("p",{class:"small"}, "Key parts: " + parts.join(", ")));
  if (e.lost_to){ const l = e.lost_to; kids.push(el("p",{class:"small"}, `Lost to ${l.ticket} on ${Q_PART[l.part]||l.part}: ${l.mine} vs ${l.theirs}`)); }
  for (const r of e.reasons||[]){ const i = qInfo(r.code, r); kids.push(el("p",{class:"small qr"}, el("span",{class:"qicon","aria-hidden":"true"}, i.icon), " ", ...timeNodes(qText(r) + (r.clears_when ? ` (starts when ${r.clears_when})` : "")))); }
  return kids;
}
function qRow(name, e, lead, ...after){
  const open = (ev)=>{ ev.preventDefault(); ev.stopPropagation(); openTicket(name, e.id); };
  return el("details",{class:"qrow","data-id":e.id},
    el("summary",{}, lead||null, e.ticket===null ? el("span",{class:"id"}, e.id) : el("a",{class:"id",href:"#",onclick:open}, e.id), " ", el("span",{class:"qt"}, e.title||""), " ",
      e.role ? el("span",{class:"tag"}, e.role) : null,
      ...(e.tags||[]).map(t=>el("span",{class:"tag"}, t)), ...after),
    el("div",{class:"qdet"}, ...qDetail(e)));
}
const qWaits = (ids)=> ids.length ? "Waits for "+ids.join(", ") : "";
// One ticket in line for the full check or the merge (T-446). Its own data-id: the ticket also has a row in another section.
function qMergeRow(name, e){
  // Like `koi ls --queue`: the tickets it waits for lead when the text does not name them.
  const by = e.blocked_by||[], named = String(e.text||"").match(/\w+-\d+/g)||[];
  const why = [qWaits(by.filter(i=>!named.includes(i))), e.text].filter(Boolean).join(" · ");
  const row = qRow(name, {id:e.id, title:e.title}, el("span",{class:"qrank"}, String(e.pos)),
    el("span",{class:"tag"}, String(e.stage||"").replace("_"," ")), why ? el("span",{class:"qwhy small muted"}, ...timeNodes(why)) : null);
  row.dataset.id = "merge:"+e.id;
  row.querySelector(".qdet").replaceChildren(el("p",{class:"muted small"}, Q_MERGE_RULE),
    el("p",{class:"small"}, qWaits(by) || "Waits for no other ticket."));
  return row;
}
function renderQueue(name, snap){
  const box = $("#tab-queue");
  // Polling re-renders every few seconds: keep the rows the user opened.
  const wasOpen = new Set([...box.querySelectorAll("details.qrow[open]")].map(d=>d.dataset.id));
  box.replaceChildren();
  if (!snap){ box.append(emptyState("No queue yet. It appears after koi's next tick.")); return; }
  const now = snap.now || {};
  box.append(el("p",{class:"qnow"}, ...timeNodes(qNowSentence(now)), qWork(now) ? el("span",{class:"qwork"}, ` · without AI: ${qWork(now)}`) : null, now.changes_at ? [" · changes ", relEl(now.changes_at)] : null));
  const strip = el("ol",{class:"qstrip","aria-label":"Pipeline"});
  for (const s of snap.stages||[]){
    const gates = s.gates||[];
    strip.append(el("li",{class:"qstage"+(gates.length?" gated":"")}, el("span",{class:"qsn"}, stageLabel(s.status)), " ", el("span",{class:"pill"}, String(s.count||0)),
      ...gates.map(g=>{ const i = qInfo(g.code, g); return el("span",{class:"qgate",title:timeStr(qText(g))}, el("span",{"aria-hidden":"true"}, i.icon), el("span",{class:"small"}, ...timeNodes(` ${qText(g)}`))); })));
  }
  box.append(strip);
  const run = snap.running||[], nxt = snap.next||[], wait = snap.waiting||[];
  const sec1 = el("section",{class:"qsec"}, el("h3",{}, "Running now"));
  if (!run.length) sec1.append(el("p",{class:"muted small"}, "Nothing is running."));
  for (const e of run) sec1.append(qRow(name, e, null, el("span",{class:"tag"+(e.ai===false?" work":"")}, e.model||"no AI"), e.since ? relEl(e.since) : null));
  box.append(sec1);
  if (Array.isArray(snap.merge_queue)){  // missing in a snapshot of an older koi
    const secM = el("section",{class:"qsec qmerge"}, el("h3",{}, "Merge queue"));
    if (!snap.merge_queue.length) secM.append(el("p",{class:"muted small"}, "Nothing is in line to be checked or merged."));
    for (const e of snap.merge_queue) secM.append(qMergeRow(name, e));
    box.append(secM);
  }
  const sec2 = el("section",{class:"qsec"}, el("h3",{}, "Next up"));
  if (!nxt.length) sec2.append(el("p",{class:"muted small"}, "Nothing is ready to start."));
  for (const e of nxt) sec2.append(qRow(name, e, el("span",{class:"qrank"}, String(e.rank==null?"-":e.rank))));
  box.append(sec2);
  const sec3 = el("section",{class:"qsec"}, el("h3",{}, "Waiting"));
  if (!wait.length) sec3.append(el("p",{class:"muted small"}, "Nothing is waiting."));
  for (const g of wait){
    const es = g.entries||[], first = ((es[0]||{}).reasons||[]).find(r=>r.code===g.code) || {};
    const known = !!Q_CODES[g.code], i = qInfo(g.code, g);
    const title = g.code==="usage_gate" && first.text ? first.text : g.summary ? g.summary : known ? i.title : (first.text ? `${g.code}: ${first.text}` : g.code);
    sec3.append(el("div",{class:"qgrp"}, el("h4",{}, el("span",{class:"qicon","aria-hidden":"true"}, known ? i.icon : (g.icon||"•")), " ", el("span",{}, ...timeNodes(title)), " ", el("span",{class:"pill"}, String(es.length))),
      first.clears_when ? el("p",{class:"muted small"}, ...timeNodes(`Starts when ${first.clears_when}`)) : null,
      ...es.map(e=>qRow(name, e, null))));
  }
  box.append(sec3);
  for (const d of box.querySelectorAll("details.qrow")) if (wasOpen.has(d.dataset.id)) d.open = true;
}
function renderHomeQueue(snap){
  const box = $("#homeQueue"); box.replaceChildren();
  if (!snap){ box.append(el("p",{class:"muted small"}, "No queue yet.")); return; }
  box.append(el("p",{class:"qnow"}, ...timeNodes(qNowSentence(snap.now))));
  const nxt = (snap.next||[]).slice(0,3);
  box.append(nxt.length ? el("ol",{class:"qhome"}, ...nxt.map(e=>el("li",{}, el("a",{href:"#",onclick:ev=>{ ev.preventDefault(); openTicket(state.selected, e.id); }}, e.id), " ", e.title||"", " ", ...(e.tags||[]).map(t=>el("span",{class:"tag"}, t)))))
                       : el("p",{class:"muted small"}, "Nothing is waiting to start."));
}
async function loadQueue(){
  const name = state.selected; let snap = null;
  if (name){ try{ snap = (await api("/api/queue?project="+encodeURIComponent(name))).queue || null; }catch(e){ snap = null; } }
  state.queue = snap; renderHomeQueue(snap); renderQueue(name, snap);
}
// cached=true re-renders the last data without asking the server (view toggles such as Show done are instant).
async function renderProject(cached){
  const name = state.selected; const panel = $("#projPanel");
  if (!name || !state.overview || !state.overview.projects.some(p=>p.name===name)){ panel.hidden=true; return; }
  panel.hidden=false;
  let d = cached && state.project && state.project.name===name ? state.project : null;
  if (!d){ try{ d = await api(`/api/projects/${name}`); }catch(e){ toast(e.message,true); return; } }
  state.project = d; if (state.overview) renderHome(state.overview);
  const p = state.overview.projects.find(x=>x.name===name);
  $("#projTitle").textContent = name;
  $("#projMeta").textContent = `${p.billing} · ${p.runner} runner · ${p.auto_merge?"merges by itself":"you merge"}${p.billing_mode==="subscription"?" · costs are "+SUB_COST_LABEL:""}`;
  $("#projPause").textContent = p.paused ? "Resume" : "Pause";
  // board
  const board = $("#tab-board");
  // The board re-renders every few seconds: keep each column's and the board's scroll position.
  const keepTop = {}; for (const c of board.querySelectorAll(".cards")) keepTop[c.dataset.st] = c.scrollTop;
  const keepLeft = board.scrollLeft;
  board.replaceChildren();
  const healthTop = $("#healthAlerts")?.scrollTop||0;
  const top = $("#boardTop"); top.replaceChildren();
  if ((d.broken||[]).length){
    top.append(el("div",{class:"blocked"}, el("h2",{}, `${d.broken.length} broken ticket file(s): koi skips them`),
      ...d.broken.map(b=>el("div",{}, `${b.file}${b.line?`, line ${b.line}`:""}: ${b.error}`,
        el("div",{class:"muted"}, "fix: " + b.hint)))));
  }
  const auto = d.tickets.filter(t=>t.autogenerated).length;
  const hl = (p.health||[]);
  // One closed line, so the board keeps the height; the choice survives the re-render every few seconds.
  const health = hl.length ? el("details",{class:"health",id:"healthAlerts",open:!!state.healthOpen,ontoggle:e=>{ state.healthOpen=e.target.open; }},
    el("summary",{}, `${hl.length} koi health alert${hl.length>1?"s":""}`),
    el("p",{class:"muted small"}, "Problems with koi itself, not with this project: no tickets are filed. Run koi doctor for details."),
    el("ul",{}, ...hl.map(a=>el("li",{},
      el("span",{class:"tag "+(a.severity==="doctor"?"blk":"warn")}, a.severity==="doctor"?"failing":"warning"), " ", a.text)))) : null;
  // Filter keeps its state across re-renders and reloads; focus is restored because the board is rebuilt every few seconds.
  if (state.hideAuto===undefined) state.hideAuto = localStorage.getItem("koi.hideAuto")==="1";
  if (auto || health) top.append(el("div",{class:"boardbar"}, auto ? el("label",{class:"chk",id:"autoFilterLbl"},
    el("input",{type:"checkbox",id:"autoFilter",checked:!!state.hideAuto,
      onchange:e=>{ state.hideAuto=e.target.checked; localStorage.setItem("koi.hideAuto", state.hideAuto?"1":"0"); renderProject(true).then(()=>$("#autoFilter")?.focus()); }}),
    `Hide koi-autogenerated tickets (${auto})`) : null, health));
  if (healthTop && health) health.scrollTop = healthTop;
  if (auto && state.hideAuto) d = {...d, tickets:d.tickets.filter(t=>!t.autogenerated)};
  const lists = {};
  const columns = d.columns||COLS.map(([id,title])=>({id,title}));
  for (const c of columns) STAGE_NAMES[c.id] = c.title;
  for (const {id:st,title:label} of columns){
    let ts = d.tickets.filter(t=>t.status===st);
    if (!ts.length && (st==="paused"||st==="needs_human"||st==="split")) continue;
    if (st==="done") ts = ts.slice(-12).reverse();
    else ts = [...ts].sort(byPriority);
    if (st==="done" && !state.doneOpen) ts = [];   // collapsed: count and link only
    const cards = el("div",{class:"cards", "data-st":st});
    const col = el("div",{class:"col","data-st":st}, el("h4",{}, label, el("span",{}, String(d.tickets.filter(t=>t.status===st).length))), cards);
    lists[st] = cards;
    if (st==="done"){   // collapsed to the count so every column fits; the link shows the latest 12
      const n = d.tickets.filter(t=>t.status==="done").length;
      col.classList.add("collapsed");
      if (n) col.append(el("button",{class:"ghost",type:"button","aria-expanded":String(!!state.doneOpen),onclick:()=>{ state.doneOpen=!state.doneOpen; renderProject(true); }}, state.doneOpen ? "Hide done" : `Show latest ${Math.min(n,12)}`));
    }
    for (const t of ts){
      const blocked = !!(t.blocked || t.status==="needs_human");
      cards.append(el("div",{class:"tk"+(blocked?" blk":""),tabindex:0,role:"button",onclick:()=>openTicket(name,t.id),onkeydown:e=>{if(e.key==="Enter")openTicket(name,t.id);}},
        el("div",{class:"idline"}, el("span",{class:"id"}, t.id), el("span",{class:"stage"}, stageLabel(t.status))),
        el("div",{class:"t"}, t.autogenerated ? [el("span",{class:"tag auto",title:"Filed by koi itself from project signals"}, "auto"), " ", t.title.replace(/^koi-autogenerated:\s*/, "")] : t.title),
        t.split_summary ? el("div",{class:"muted small"}, t.split_summary) : null,
        el("div",{class:"tags"},
          t.resolver ? el("span",{class:"tag",title:"Conflict resolver runs and their cost"}, t.resolver.text) : null,
          prioTag(t),
          blocked ? el("span",{class:"tag blk"}, "blocked") : null,
          t.status==="needs_human" ? el("span",{class:"tag warn"+(t.waiting_since?" since":"")}, t.waiting_since ? sinceNodes("waits for your answer since ", t.waiting_since) : "waiting for you") : null,
          t.waits_ok ? el("span",{class:"tag warn"}, "waits for your OK") : null,
          t.role_tag ? el("span",{class:"tag"+(t.run?" live":"")}, t.role_tag) : null,
          t.work ? el("span",{class:"tag work",title:"Runs now, without AI"}, `${t.work.label} · no AI`) : null,
          t.complexity ? el("span",{class:"tag"}, t.complexity) : null,
          t.risk==="sensitive" ? el("span",{class:"tag warn"}, "sensitive") : null,
          t.proof>0 ? el("span",{class:"tag ok",title:`${t.proof} proof file(s)`}, "proof")
            : t.no_proof ? el("span",{class:"tag",title:t.no_proof,"aria-label":`no proof: ${t.no_proof}`}, "no proof") : null,
          t.cost ? el("span",{class:"tag"}, money(t.cost)) : null,
          t.waiting_to_plan ? el("span",{class:"tag"}, "waiting to be planned") : null,
          t.merge_stage ? el("span",{class:"tag merge-"+t.merge_stage.stage, title:"Merge queue"}, t.merge_stage.label) : null,
          t.merge_stage && t.merge_stage.no_ai && !t.work ? el("span",{class:"tag"}, "no AI") : null,
          t.replans ? el("span",{class:"tag"}, `re-planned ${t.replans}×`) : null)));
    }
    if (!ts.length && !(st==="done" && d.tickets.some(t=>t.status==="done"))) cards.append(el("div",{class:"muted small"},"—"));
    board.append(col);
  }
  for (const [st,c] of Object.entries(lists)) c.scrollTop = keepTop[st] || 0;
  board.scrollLeft = keepLeft;
  fillStageSelect(board);
  renderDeps(name, d);
  // runs
  if (state.tab==="runs") loadOverhead(name);
  const runs = $("#runsTable"); runs.replaceChildren();
  const runRows = d.runs.map(r=>el("tr",{},
    el("td",{}, r.id), el("td",{}, r.ticket), el("td",{}, r.role), el("td",{title:r.model_reason||""}, r.model), el("td",{}, r.outcome||r.status),
    el("td",{}, money(r.cost)), el("td",{}, r.turns), el("td",{}, relEl(r.started)),
    el("td",{}, el("button",{class:"ghost","aria-label":`transcript of run ${r.id}`,onclick:()=>openRun(name,r)},"transcript"))));
  runs.append(runRows.length ? rowsTable(["run","ticket","role","model","outcome","cost","turns","age",""], runRows, "Agent runs") : emptyState("No agent runs yet.", true));
  // release
  const rl = d.release || {unreleased:[]};
  $("#relTab").textContent = rl.unreleased.length ? `Release (${rl.unreleased.length})` : "Release";
  const none = !rl.unreleased.length;
  if (state.tab==="history") await renderHistory(name);
  fill($("#tab-release"),
    el("div",{class:"relhead"},
      el("div",{class:"muted small"}, `Last release: ${rl.last_tag ? rl.last_tag+(rl.last_date?" ("+fmtTime(rl.last_date)+")":"") : "none yet"} · ${rl.work_branch||"?"} → ${rl.release_branch||"?"}${rl.mode==="auto"?" · releases automatically":""}`),
      rl.blocked_since ? el("div",{class:"muted small"}, `Release blocked since ${fmtTime(rl.blocked_since)}`+(rl.max_wait_days?` · forced after ${rl.max_wait_days} days`:" · never forced")) : null,
      el("button",{id:"releaseBtn",class:"fit",disabled:none,title:none?"Nothing to release":"",onclick:()=>{ if (confirm(`Release ${name}? This tags and pushes ${rl.release_branch}.`)) act(`/api/projects/${name}/release`); }}, "Release")),
    el("div",{id:"relDecision",class:"muted small"}, rl.decision
      ? `Last release check (${fmtTime(rl.decision.at)}): ${rl.decision.action} — ${rl.decision.reason}` + (rl.rules ? ` · rules: ${rl.rules.mode}, release_every ${rl.rules.release_every}` : "")
      : "No release check yet."),
    rl.failed ? el("div",{class:"idlebox",role:"alert"}, "Last automatic release attempt: "+rl.failed) : null,
    none ? emptyState("Nothing merged since the last release.")
         : el("ul",{id:"unreleased","aria-label":"Unreleased tickets"}, ...rl.unreleased.map(t=>el("li",{}, el("b",{},t.id), t.title))));
  // summary
  $("#tab-summary").replaceChildren(d.summary ? el("pre",{style:"max-height:none"}, d.summary) : emptyState("The planner writes this the first time it plans."));
  // events
  const ev = $("#events"); ev.replaceChildren();
  for (const e of d.events) ev.append(el("div",{class:"ev "+e.kind}, el("div",{class:"k"}, relEl(e.ts), ` · ${e.kind}${e.ticket?" · "+e.ticket:""}`), el("div",{}, ...timeNodes(e.message.split("\n")[0]))));
  if (!d.events.length) ev.append(el("div",{class:"empty"},"Nothing yet."));
}

const PRIORITIES = {1:"urgent",2:"high",3:"normal",4:"low",5:"someday"};
function prioSelect(label, value){
  const sel = el("select",{"aria-label":label});
  for (const [n,name] of Object.entries(PRIORITIES)) sel.append(el("option",{value:n}, `${n} · ${name}`));
  sel.value = String(value); return sel;
}
$("#ideaPriority").replaceWith(Object.assign(prioSelect("Priority",3),{id:"ideaPriority",className:"fit"}));
