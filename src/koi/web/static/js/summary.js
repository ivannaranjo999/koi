// ---- Summary: usage, Now and Released. Needs you is needs.js, Next and Done today are home.js.
const nowRows = new Map();  // key -> {sig, node}: an unchanged row is not rebuilt, so focus and "why" stay
const nowOpen = new Set();  // rows whose "why" is open

function renderSummary(o){
  renderSumUsage(o);
  renderNow();
  renderReleased();
}
function renderSumUsage(o){
  const ws = usageWindows(o);
  $("#sumUsageBox").hidden = !ws.length;
  fill($("#sumUsage"), ...ws.map(w=>usageBar(w)));
}
// Now counts AI runs and the work without AI of every project, both as the pond has them (api_pond.py).
function renderNow(){
  if (!pondData) return;
  const list = $("#nowList"), agents = pondData.agents, d = state.project;
  const work = pondData.work || [];
  const several = new Set([...agents, ...work].map(a=>a.project)).size > 1, keep = holdFocus(list);
  const items = agents.map(a=>({key:pondKey(a), sig:[a, several, stageOf(a.ticket, a.project)?.textContent], draw:()=>nowAgent(a, pondKey(a), several), agent:a}))
    .concat(work.map(w=>({key:pondWorkKey(w), sig:[w, several, stageOf(w.tickets[0], w.project)?.textContent],
      draw:()=>nowWork(w, several), work:w})));
  const keys = new Set(items.map(x=>x.key));
  for (const [key, row] of nowRows) if (!keys.has(key)){ row.node.remove(); nowRows.delete(key); nowOpen.delete(key); }
  list.querySelector('[data-row="none"]')?.remove();
  items.forEach((item, i)=>{
    const sig = JSON.stringify(item.sig);
    let row = nowRows.get(item.key);
    if (!row || row.sig !== sig){
      const node = item.draw();
      if (row) row.node.replaceWith(node);
      nowRows.set(item.key, row = {sig, node});
    }
    if (list.children[i] !== row.node) list.insertBefore(row.node, list.children[i] || null);
    if (item.agent) row.node.querySelector(".ptime").textContent = pondTime(item.agent);
    if (item.work) row.node.querySelector(".ptime").textContent = workText(item.work, ", ");
  });
  if (!items.length) list.append(el("li",{class:"muted","data-row":"none"}, "Nothing is running."));
  const note = pondData.notes.join(" ");
  if ($("#nowNotes").textContent !== note) $("#nowNotes").textContent = note;
  keep();
  camKeep(new Set([...agents.map(pondKey), ...pondYoung(pondData).map(pondWorkKey)]));
}
// One piece of work without AI: its young koi (once it has one), title, the label of the pond and the stage.
function nowWork(w, several){
  const key = pondWorkKey(w);
  const title = w.tickets.length ? el("button",{type:"button",class:"ptitle","data-fk":"open "+key,"data-ticket":"pond:"+key,
    onclick:()=>pondWorkOpen(w)}, w.title) : w.title;
  return el("li",{class:"nowrow nowwork"}, w.fish ? camView(key, ()=>pondWorkOpen(w)) : null, el("div",{class:"nowtext"},
    el("div",{class:"nowhead"}, el("div",{class:"ntitle"}, title),
      el("span",{class:"muted small"}, several ? w.project + ", " : null, el("span",{class:"ptime"}))),
    stageOf(w.tickets[0], w.project)));
}
// One running agent: title (opens the run), who and how long, then what its run tells, its warning and its buttons.
function nowAgent(a, key, several){
  const who = pondWho(a), title = a.title || who;
  const open = a.run == null ? title : el("button",{type:"button",class:"ptitle","data-fk":"open "+key,"data-ticket":"pond:"+key,
    "aria-label":`${title}: watch the ${who}`, onclick:()=>pondRun(a)}, title);
  const buttons = a.running && a.ticket ? runButtons(a.project, {id:a.run, role:a.role_name, ticket:a.ticket}) : [];
  buttons.forEach((b, i)=>{ b.dataset.fk = `run${i} ${key}`; });
  const why = a.warnings.length ? el("details",{class:"pwhy", open:nowOpen.has(key), ontoggle:e=>{ nowOpen[e.target.open ? "add" : "delete"](key); }},
    el("summary",{"data-fk":"why "+key}, "why"), el("ul",{}, ...a.warnings.map(w=>el("li",{}, w)))) : null;
  const facts = [a.model, a.cost, a.signals.turns, a.signals.files, a.signals.tests, a.load].filter(Boolean);
  return el("li",{class:"nowrow" + (a.warnings.length ? " warned" : "")}, camView(key, pondRow(a).open), el("div",{class:"nowtext"},
    el("div",{class:"nowhead"}, el("div",{class:"ntitle"}, open),
      el("span",{class:"muted small"}, pondBrief(a, several) + ", ", el("span",{class:"ptime"}))),
    a.phase ? el("p",{class:"pphase"}, a.phase) : null,
    facts.length ? el("p",{class:"nowfacts muted small"}, ...facts.map(x=>el("span",{}, x))) : null,
    a.warning_word ? el("span",{class:"tag warn pbadge"}, pondWarn(a.warning_word)) : null,
    why,
    stageOf(a.ticket, a.project),
    buttons.length ? el("div",{class:"runctl"}, ...buttons) : null));
}
// The stage of a ticket of the selected project, as small progress (home.js).
function stageOf(ticket, project){
  const d = state.project, t = d && (!project || project === d.name) && (d.tickets||[]).find(x=>x.id === ticket);
  return t ? stageSteps(d, t.column || t.status) : null;
}
function renderReleased(){
  const d = state.project && state.project.name === state.selected ? state.project : null;
  const list = d && d.releases || [];
  $("#releasedBox").hidden = !list.length;
  homeList("#releasedList", list.map(r=>el("li",{class:"rel","data-row":r.tag}, el("span",{}, r.tag), el("span",{class:"muted small"}, whenEl(r.at)))),
    [state.selected, list], "");
}
