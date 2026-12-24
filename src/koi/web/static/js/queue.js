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
  for (const t of e.extra||[]) kids.push(el("p",{class:"small muted"}, ...timeNodes(t)));
  return kids;
}
function qRow(name, e, lead, ...after){
  const open = (ev)=>{ ev.preventDefault(); ev.stopPropagation(); openTicket(name, e.id); };
  return el("details",{class:"qrow","data-id":e.id},
    el("summary",{"data-fk":"row:"+e.id}, lead||null, e.ticket===null ? el("span",{class:"id"}, e.id) : el("a",{class:"id",href:"#","data-ticket":e.id,onclick:open,"data-fk":"id:"+e.id}, e.id), " ", el("span",{class:"qt"}, e.title||""), " ",
      e.role ? el("span",{class:"tag"}, e.role) : null,
      ...(e.tags||[]).map(t=>el("span",{class:"tag"}, t)), ...after),
    el("div",{class:"qdet"}, ...qDetail(e)));
}
// Ticket id -> the text of the first reason it waits, for the one line on its board card.
function queueWhys(snap){
  const out = new Map();
  for (const g of (snap && snap.waiting) || []) for (const e of g.entries||[]){ const r = (e.reasons||[])[0]; if (r) out.set(e.id, qText(r)); }
  return out;
}
const qWaits = (ids)=> ids.length ? "Waits for "+ids.join(", ") : "";
// One ticket in line for the full check or the merge (T-446). Its own data-id: the ticket also has a row in another section.
function qMergeRow(name, e){
  // Like `koi ls --queue`: the tickets it waits for lead when the text does not name them.
  const by = e.blocked_by||[], named = String(e.text||"").match(/\w+-\d+/g)||[];
  const why = [qWaits(by.filter(i=>!named.includes(i))), e.text].filter(Boolean).join(" · ");
  const stage = String(e.stage||"").replace(/_/g," ");
  const row = qRow(name, {id:e.id, title:e.title}, el("span",{class:"qrank"}, String(e.pos)),
    waitWord({short:e.short}, stage));
  for (const k of row.querySelectorAll("[data-fk]")) k.dataset.fk = "merge:" + k.dataset.fk;
  row.dataset.id = "merge:"+e.id;
  row.querySelector(".qdet").replaceChildren(el("p",{class:"small"}, stage, why ? ": " : "", ...timeNodes(why)),
    el("p",{class:"muted small"}, Q_MERGE_RULE),
    el("p",{class:"small"}, qWaits(by) || "Waits for no other ticket."));
  return row;
}
function renderQueue(name, snap){
  const box = $("#tab-queue");
  // Polling re-renders every few seconds: keep the rows the user opened.
  const wasOpen = new Set([...box.querySelectorAll("details.qrow[open], details.why[open]")].map(d=>d.dataset.id));
  const refocus = holdFocus(box);
  box.replaceChildren();
  if (!snap){ box.append(emptyState("No queue yet. It appears after koi's next tick.")); return; }
  const now = snap.now || {};
  const limit = now.limit;
  box.append(el("p",{class:"qnow"}, "agents ", agentSlots(now.agents_used||0, now.agents_max), limit ? [" ", waitWord(limit, qInfo(limit.code, limit).title)] : null,
    qWork(now) ? el("span",{class:"qwork"}, ` · without AI: ${qWork(now)}`) : null, now.changes_at ? [" · changes ", relEl(now.changes_at)] : null));
  const strip = el("ol",{class:"qstrip","aria-label":"Pipeline"}), said = limit ? [qNowSentence(now)] : [];
  for (const s of snap.stages||[]){
    const gates = s.gates||[];
    for (const g of gates) said.push(`${stageLabel(s.status)}: ${qText(g)}`);
    strip.append(el("li",{class:"qstage"+(gates.length?" gated":"")}, el("span",{class:"qsn"}, stageLabel(s.status)), " ", el("span",{class:"pill"}, String(s.count||0)),
      ...gates.map(g=>el("span",{class:"qgate",title:timeStr(qText(g))}, waitWord(g, qInfo(g.code, g).title)))));
  }
  if (said.length) box.append(el("details",{class:"why","data-id":"why:now"}, el("summary",{"data-fk":"why:now"}, "why"),
    ...said.map(t=>el("p",{class:"small"}, ...timeNodes(t)))));
  box.append(strip);
  const secs = el("div",{class:"qsecs"});
  const run = snap.running||[], nxt = snap.next||[], wait = snap.waiting||[];
  const sec1 = el("section",{class:"qsec"}, el("h3",{}, "Running now"));
  if (!run.length) sec1.append(el("p",{class:"muted small"}, "none"));
  for (const e of run) sec1.append(qRow(name, e, null, el("span",{class:"tag"+(e.ai===false?" work":"")}, e.model||"no AI"), e.since ? relEl(e.since) : null));
  secs.append(sec1);
  if (Array.isArray(snap.merge_queue)){  // missing in a snapshot of an older koi
    const secM = el("section",{class:"qsec qmerge"}, el("h3",{}, "Merge queue"));
    if (!snap.merge_queue.length) secM.append(el("p",{class:"muted small"}, "none"));
    for (const e of snap.merge_queue) secM.append(qMergeRow(name, e));
    secs.append(secM);
  }
  const sec2 = el("section",{class:"qsec"}, el("h3",{}, "Next up"));
  if (!nxt.length) sec2.append(el("p",{class:"muted small"}, "none"));
  for (const e of nxt) sec2.append(qRow(name, e, el("span",{class:"qrank"}, String(e.rank==null?"-":e.rank))));
  secs.append(sec2);
  const sec3 = el("section",{class:"qsec"}, el("h3",{}, "Waiting"));
  if (!wait.length) sec3.append(el("p",{class:"muted small"}, "none"));
  for (const g of wait){
    const es = g.entries||[], reasons = es.map(e=>(e.reasons||[])[0]||{}), first = ((es[0]||{}).reasons||[]).find(r=>r.code===g.code) || {};
    const known = !!Q_CODES[g.code], i = qInfo(g.code, g);
    const title = g.code==="usage_gate" && first.text ? first.text : g.summary ? g.summary : known ? i.title : (first.text ? `${g.code}: ${first.text}` : g.code);
    // one word for the group when every ticket has the same, else the word of the code
    const same = new Set(reasons.map(r=>r.short)).size===1 ? reasons[0].short : null;
    // each row's own reason already says when it starts; the group's line is only for a row that lacks it
    const extra = e=>[g.summary, first.clears_when && !g.summary && !(e.reasons||[]).some(r=>r.clears_when===first.clears_when) ? `Starts when ${first.clears_when}` : ""].filter(Boolean);
    sec3.append(el("div",{class:"qgrp"}, el("h4",{title:timeStr(title)}, waitWord({code:g.code, short:same||g.word}, i.title), " ", el("span",{class:"pill"}, String(es.length))),
      ...es.map((e,n)=>qRow(name, {...e, extra:extra(e)}, null, waitWord(reasons[n], i.title)))));
  }
  secs.append(sec3);
  box.append(secs);
  for (const d of box.querySelectorAll("details.qrow, details.why")) if (wasOpen.has(d.dataset.id)) d.open = true;
  refocus();
}
async function loadQueue(){
  const name = state.selected; let snap = null;
  if (name){ try{ snap = (await api("/api/queue?project="+encodeURIComponent(name))).queue || null; }catch(e){ snap = null; } }
  state.queue = snap; renderQueue(name, snap);
}
