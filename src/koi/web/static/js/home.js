function renderHeader(o){
  $("#ver").textContent = "v"+o.version;
  const on = o.supervisor && o.supervisor.running;
  $("#supdot").className = "dot "+(on?"on":"off");
  const act = on && (o.supervisor.activity || o.supervisor.busy) ? ` · busy: ${o.supervisor.activity || "working"}` : "";
  const sup = $("#sup");
  sup.className = on ? "muted small" : "supWarn";
  fill(sup, ...timeNodes(on ? `running${act}` : "koi is not running: start it with koi up -d"));
  renderSpeed(o);
  const m = $("#meters"); m.replaceChildren();
  if (o.usage && o.usage.windows){
    const stop = (1-(o.usage.reserve_for_me||0))*100;
    for (const w of o.usage.windows){
      const bar = el("div",{class:"bar",role:"meter","aria-valuemin":0,"aria-valuemax":100,"aria-valuenow":w.pct,"aria-label":w.name+" usage"});
      bar.append(el("i",{style:`width:${Math.min(w.pct,100)}%`}), el("b",{style:`left:${stop}%`,title:"koi stops here (your reserve)"}));
      m.append(el("div",{class:"meter"}, el("div",{class:"lbl"}, el("span",{}, w.name), el("span",{}, `${Math.round(w.pct)}%`+(w.resets?` · resets ${fmtTime(w.resets)}`:" · reset time unknown"))), bar));
    }
  } else m.append(el("span",{class:"muted small"}, ...timeNodes(o.gate || "usage: n/a")));
  if (o.image && o.image.warning) m.append(el("span",{class:"tag warn small"}, "⚠ "+o.image.warning));
  if (o.gate) m.title = timeStr(o.gate);
  const d = $("#disk");
  d.hidden = !o.disk;
  if (o.disk) d.textContent = ".koi " + bytes(o.disk.bytes);
}

function renderIdeaSelect(o){
  const sel = $("#ideaProject"); const cur = sel.value || state.selected;
  sel.replaceChildren(...o.projects.map(p=>el("option",{value:p.name}, p.name)), el("option",{value:"__new__"},"＋ New project…"));
  sel.value = [...sel.options].some(x=>x.value===cur) ? cur : (o.projects[0]?o.projects[0].name:"__new__");
  syncIdeaMode();
}
function syncIdeaMode(){
  const isNew = $("#ideaProject").value==="__new__";
  $("#newName").style.display = isNew? "" : "none";
  $("#ideaHint").textContent = isNew? "koi creates a new git repository and starts planning." : "";
}

// What waits for the person in one project: planner questions and blocks, approval gates and failed deploys.
function needCount(p){ return ((p.counts||{}).needs_human||0) + (p.waiting_ok||0) + (p.failed_deploys||0); }

function renderProjects(o){
  const box = $("#projects"); box.replaceChildren();
  if (!o.projects.length){ box.append(el("div",{class:"card empty"},"No projects yet. Create one with an idea above, or add an existing repository.")); return; }
  for (const p of o.projects){
    const c = p.counts||{};
    const card = el("div",{class:"card proj"+(p.name===state.selected?" sel":""), tabindex:0, role:"button", "aria-pressed":p.name===state.selected,
      onclick:()=>selectProject(p.name), onkeydown:e=>{ if(e.key==="Enter"||e.key===" "){ e.preventDefault(); selectProject(p.name);} }},
      el("h3",{}, p.name, el("span",{class:"pill "+(p.state||"")}, p.state||"?")),
      el("div",{class:"muted small",style:"margin-top:6px"}, ...timeNodes(p.detail)),
      el("div",{class:"stats"},
        el("span",{}, el("b",{}, p.open||0), " open"),
        el("span",{}, el("b",{}, (p.active||[]).length), " working"),
        el("span",{}, el("b",{}, needCount(p)), " need you"),
        el("span",{}, el("b",{}, money(p.cost_today)), " today"),
        el("span",{}, el("b",{}, money(p.cost_month)), " month")),
      p.billing_mode==="subscription" ? el("div",{class:"muted small",style:"margin-top:4px"}, "Costs are "+SUB_COST_LABEL) : null,
      p.state==="idle" ? el("div",{class:"idlebox"},"🌙 No more work here. Send an idea and the team starts again.") : null,
      p.paused ? el("div",{class:"idlebox",style:"border-color:var(--line);color:var(--muted);background:none"},"Paused by you.") : null,
      p.digest ? digestCard(p.digest) : null);
    box.append(card);
  }
}

function digestCard(d){
  const list=(rows)=>rows.map(r=>`${r.id} ${r.title||r.text}`).join("; ");
  const line=(k,v)=>el("div",{class:"small",style:"margin-top:2px"}, el("b",{},k+" "), v);
  return el("div",{class:"idlebox digest",style:"border-color:var(--line);color:var(--text);background:none;text-align:left"},
    el("b",{},"While paused: digest"),
    line("Since", fmtTime(d.since)),
    line(`Merged (${d.merged.length}):`, d.merged.length?list(d.merged):"nothing"),
    line("Cost:", money(d.cost)),
    line(`Needs you (${d.needs_you.length}):`, d.needs_you.length?list(d.needs_you):"nothing"),
    line("Next:", d.resume_at?`koi resumes ${fmtTime(d.resume_at)} (${relTime(d.resume_at)})`:"not waiting"),
    d.first.length ? line("Runs first:", list(d.first)) : null);
}

// Speed (T-299): one sentence on why koi runs fewer agents than it may (cause, numbers, effect, way back).
// Shown in the top-bar pill, the Home card and the board header; each opens the #speedPanel details dialog.
const SPEED_WARN = new Set(["week_pace","session_pace","usage_line","unknown_usage","api_cap","paused","usage_pause","same_file_cap"]);
const SET_WHY = {"billing.pace":"which windows koi paces","billing.pace_week_slow":"how far ahead of the week koi still runs 1 agent",
  "billing.pace_week_full":"how far ahead of the week koi runs at full speed","billing.reserve_for_me":"usage koi keeps for you",
  "billing.slow_band":"the band before the usage line where koi slows to 1","billing.max_parallel":"agents at once in this project",
  "limits.max_same_file":"in-flight tickets that may touch the same file","billing.per_day_usd":"API spending per day","billing.per_month_usd":"API spending per month"};
function speedOf(o){ return o && o.supervisor && o.supervisor.running ? o.speed : null; }
function renderSpeed(o){
  const sp = speedOf(o), warn = sp && SPEED_WARN.has(sp.cause);
  for (const [id, txt] of [["#speedPill", sp && sp.short], ["#gateLine", sp && sp.text], ["#boardSpeed", sp && sp.text]]){
    const b = $(id); if (!b) continue;
    b.hidden = !sp; fill(b, el("span",{}, ...timeNodes(txt || "")));  // one child: the pill is a flex box
    b.classList.toggle("warn", !!warn);
    if (sp){ b.title = timeStr(sp.detail || sp.text) + " (click for details)"; b.onclick = ()=>openSpeed(); }
  }
  const dlg = $("#speedPanel"); if (dlg && dlg.open) fillSpeed(sp);
}
function winRow(w, lead){
  const n = w.name === "week" ? "Week (7 days)" : w.name === "session" ? "Session (5 hours)" : w.name;
  const ahead = w.ahead == null ? "timing unknown" : `${w.ahead > 0 ? w.ahead + " points ahead" : w.ahead < 0 ? (-w.ahead) + " points behind" : "on pace"}`;
  return el("tr",{class:lead?"lead":null}, el("th",{scope:"row"}, n), el("td",{}, `${w.pct}%`), el("td",{}, w.passed == null ? "?" : `${w.passed}%`),
    el("td",{}, ahead), el("td",{}, `full speed up to +${w.full}, 1 agent up to +${w.slow}, then wait`), el("td",{}, w.resets ? fmtTime(w.resets) : "unknown"));
}
function fillSpeed(sp){
  fill($("#speedText"), ...timeNodes(sp ? sp.text : "koi is not running."));
  const wb = $("#speedWins"); wb.replaceChildren();
  if (sp && sp.detail) wb.append(el("p",{class:"muted small"}, ...timeNodes(sp.detail)));
  const ws = sp && sp.windows || [];
  if (ws.length){
    const leadName = sp.cause === "week_pace" ? "week" : sp.cause === "session_pace" ? "session" : "";
    wb.append(el("h3",{}, "Usage windows"), el("div",{class:"rowswrap"}, el("table",{class:"rows speedwins","aria-label":"Usage windows"},
      el("thead",{}, el("tr",{}, ...["window","used","time passed","pace","bands","resets"].map(h=>el("th",{scope:"col"}, h)))),
      el("tbody",{}, ...ws.map(w=>winRow(w, w.name === leadName))))));
    for (const tr of wb.querySelectorAll("tbody tr")) [...tr.children].forEach((td,i)=>td.setAttribute("data-label", ["window","used","time passed","pace","bands","resets"][i]));
  } else if (sp) wb.append(el("p",{class:"muted small"}, "No usage window details yet (API billing, or koi has not read /usage)."));
  if (sp && sp.also) wb.append(el("p",{class:"small"}, ...timeNodes("Also limiting: " + sp.also + ".")));
  const sb = $("#speedSet"); sb.replaceChildren();
  if (sp && sp.settings && sp.settings.length){
    sb.append(el("h3",{}, "Settings that change this"), el("ul",{class:"speedsets"}, ...sp.settings.map(k=>el("li",{},
      el("a",{href:"#/settings",onclick:ev=>{ ev.preventDefault(); $("#speedPanel").close(); openSettingsFor(k); }}, k),
      SET_WHY[k] ? el("span",{class:"muted small"}, " · " + SET_WHY[k]) : null))));
  }
}
function openSpeed(){
  const dlg = $("#speedPanel"); fillSpeed(speedOf(state.overview));
  $("#speedClose").onclick = ()=>dlg.close();
  dlg.onclick = ev=>{ if (ev.target === dlg) dlg.close(); };  // only the backdrop is the dialog itself (padding sits on .speedbody)
  if (!dlg.open) dlg.showModal();
}
function openSettingsFor(key){
  go("settings","settings");
  setTimeout(()=>{ const f = document.querySelector(`#tab-settings input[data-key="${key}"], #tab-settings select[data-key="${key}"], #tab-settings [data-key="${key}"] input`); if (f){ f.scrollIntoView({block:"center"}); if (f.focus) f.focus(); } }, 400);
}
const LILY_SVG = '<svg class="lilysvg" viewBox="0 0 64 40" focusable="false" aria-hidden="true"><ellipse class="leaf" cx="32" cy="28" rx="26" ry="9"/><path class="st" d="M32 28l16-10" stroke-width="3"/><circle class="p" cx="32" cy="14" r="6"/><circle class="c" cx="32" cy="14" r="2.4"/></svg>';
function lilyPad(){ const e = el("span",{class:"lilypad","aria-hidden":"true"}); e.innerHTML = LILY_SVG; return e; }
// Shared list rows (T-259): one component for Runs, History, Models, Maintenance. koi.css shows a table at >= 768px
// and stacked, labelled rows below; each cell carries its column name in data-label for the stacked layout.
// Columns in WIDE_COLS take a full line in the stacked layout (long text).
const WIDE_COLS = new Set(["message","why","result","runs (judged/total)"]);
function rowsTable(heads, rows, label, emptyText){
  if (!rows.length) return emptyState(emptyText || "Nothing to show yet.", true);
  const tb = el("tbody",{}, ...rows);
  for (const tr of tb.children) [...tr.children].forEach((td,i)=>{ if (heads[i]){ td.setAttribute("data-label", heads[i]); if (WIDE_COLS.has(heads[i])) td.classList.add("wide"); } else td.classList.add("act"); });
  return el("div",{class:"rowswrap"}, el("table",{class:"rows","aria-label":label||null}, el("thead",{}, el("tr",{}, ...heads.map(h=>el("th",{scope:"col"}, h||el("span",{class:"sr"},"actions"))))), tb));
}
// Empty state: a lily pad (or ripples) and one plain sentence.
function emptyState(text, ripple){ return el("div",{class:"empty lily"}, ripple ? el("span",{class:"ripples","aria-hidden":"true"}) : lilyPad(), el("p",{}, text)); }
// A small meter whose fill grows as it scrolls into view (CSS only: .fillview); the number stays readable next to it.
function miniMeter(frac, label){
  const pct = Math.max(0, Math.min(100, Math.round((frac||0)*100)));
  return el("span",{class:"mini"}, el("span",{class:"mbar fillview",role:"meter","aria-valuemin":0,"aria-valuemax":100,"aria-valuenow":pct,"aria-label":label}, el("i",{style:`width:${pct}%`})), el("span",{class:"mval"}, pct+"%"));
}
// An original little koi (body, tail, fin, eye). The swimming is CSS only (.pondfish).
const FISH_SVG = '<svg class="fishsvg" viewBox="0 0 64 32" focusable="false" aria-hidden="true"><path class="f" d="M4 16c8-12 26-14 38-4l16-8-4 12 4 12-16-8C30 30 12 28 4 16z"/><path class="p" d="M20 9c6 2 9 6 9 7s-3 5-9 7" opacity=".35"/><circle class="w" cx="12" cy="14" r="2"/></svg>';
function pondFish(i){ const e = el("span",{class:"pondfish","aria-hidden":"true",style:`--i:${i}`}); e.innerHTML = FISH_SVG; return e; }
function roleWord(r){ return r.role ? r.role : "agent"; }
function renderHome(o){
  const st = $("#homeState"), sup = o.supervisor, on = sup && sup.running;
  const runs = o.projects.reduce((n,p)=>n+(p.active||[]).length,0);
  const need = o.projects.reduce((n,p)=>n+needCount(p),0);
  const noun = o.projects.some(p=>p.failed_deploys) ? "thing" : "ticket";  // a failed deploy is not a ticket
  let txt, cls = "ok";
  if (!on){ txt = "koi is not running. Start it with koi up -d."; cls = "bad"; }
  else if (o.projects.length && o.projects.every(p=>p.paused)){ txt = "Paused by you. Nothing new starts until you resume."; cls = "warn"; }
  else if (speedOf(o) && o.speed.paused){ txt = "Paused."; cls = "warn"; }
  else if (speedOf(o) && SPEED_WARN.has(o.speed.cause) && o.speed.cause !== "same_file_cap"){ txt = "Slower than full speed."; cls = "warn"; }  // #gateLine below names the reason (T-377)
  else if (runs) txt = `Running: ${runs} agent${runs===1?"":"s"} working.`;
  else if (o.projects.length && o.projects.every(p=>p.state==="idle")) txt = "Idle: no more work. Send an idea to start again.";
  else txt = "Running: ready for work.";
  if (on && need && !(speedOf(o) && SPEED_WARN.has(o.speed.cause) && o.speed.cause !== "same_file_cap") && !(speedOf(o) && o.speed.paused)) txt += ` ${need} ${noun}${need===1?"":"s"} need${need===1?"s":""} you.`;
  st.className = "statline "+cls; fill(st, ...timeNodes(txt));
  const d = state.project, nx = $("#homeNext"), rl = $("#homeRel");
  nx.replaceChildren(); rl.replaceChildren();
  const planned = d ? (d.tickets||[]).filter(t=>t.status==="planned").sort((a,b)=>(a.priority||9)-(b.priority||9))[0] : null;
  if (planned) nx.append(el("a",{href:"#",onclick:e=>{ e.preventDefault(); openTicket(d.name, planned.id); }}, planned.id), " ", planned.title);
  else nx.append(d ? "Nothing is ready to start." : "…");
  const r = d && d.release;
  if (r && r.last_tag) rl.append(r.last_tag, ...(r.last_date ? [" · ", relEl(r.last_date)] : []));
  else rl.append(d ? "No release yet." : "…");
}
function renderAgents(o){
  renderSpeed(o);
  renderHome(o);
  const box=$("#agents"); box.replaceChildren();
  const runs = o.projects.flatMap(p=>(p.active||[]).map(r=>({...r, project:p.name})));
  if (!runs.length){ box.append(el("div",{class:"empty"},"The pond is calm: no agent is working right now.")); return; }
  runs.forEach((r,i)=>{
    const open = state.openRun===`${r.project}/${r.id}`;
    const div = el("div",{class:"agent"},
      el("div",{class:"lane"}, pondFish(i)),
      el("div",{class:"top"},
        el("div",{}, el("strong",{}, roleWord(r)), " · ", r.project, " ", el("span",{class:"muted"}, r.ticket)),
        el("span",{class:"tag live"}, el("span",{class:"pulse","aria-hidden":"true"}), `${r.model} · `, relEl(r.started))),
      el("div",{class:"row",style:"margin-top:8px"}, el("button",{class:"fit",onclick:()=>{ state.openRun = open?null:`${r.project}/${r.id}`; refresh(); }}, open?"Hide transcript":"Watch live"),
        el("button",{class:"fit ghost",onclick:()=>openTicket(r.project, r.ticket)}, "Ticket")));
    if (open){ const pre=el("pre",{id:"live-"+r.id},"loading…"); div.append(pre); loadTranscript(r.project, r.id, pre, true); }
    box.append(div);
  });
}
async function loadTranscript(project, id, pre, follow){
  try{ const t = await api(`/api/projects/${project}/runs/${id}/transcript`); pre.textContent = t.text || "(nothing yet)"; if(follow) pre.scrollTop = pre.scrollHeight; }
  catch(e){ pre.textContent = e.message; }
}
