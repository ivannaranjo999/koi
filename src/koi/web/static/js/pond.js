// ---- The Pond (T-526): one card per running agent of every project, asked for only while the page is shown.
// The words come from the server (api_pond.py); only the running time is counted here.
const FISH = `<svg viewBox="0 0 72 40" focusable="false" aria-hidden="true"><g class="swim">
<path class="tail" d="M20 20C14 17 9 9 2 8c3 6 3 8 3 12s0 6-3 12c7-1 12-9 18-12z"/>
<path class="fin" d="M40 12c-1-5-6-9-12-9 2 4 3 7 4 11zM40 28c-1 5-6 9-12 9 2-4 3-7 4-11z"/>
<path class="body" d="M17 20c6-8 17-12 30-11 12 1 21 7 22 11-1 4-10 10-22 11-13 1-24-3-30-11z"/>
<path class="patch" d="M35 10c7-2 13-1 14 3-2 5-9 3-10 7s-9 4-9-2c0-4 2-6 5-8zM55 24c3-2 7-1 8 1-2 2-6 4-10 4z"/>
<circle class="eye" cx="61" cy="16" r="1.8"/></g></svg>`;
const POND_TINT = {planner:"role-planner", programmer:"role-programmer", uiux:"role-uiux", reviewer:"role-reviewer", tester:"role-tester"};
const pondCards = new Map();  // key -> {sig, node}: an unchanged card is not rebuilt, so it keeps swimming
const pondOpen = new Set();   // cards whose "why" is open
let pondAsked = 0;

async function loadPond(){
  if (document.body.dataset.place !== "pond") return;
  const mine = ++pondAsked;
  try{
    const d = await api("/api/pond");
    if (mine === pondAsked) renderPond(d);
  }catch(e){ if (mine === pondAsked) $("#pondSay").textContent = "Could not load the pond: " + e.message; }
}
function pondKey(a){ return a.run != null ? `${a.project}/${a.run}` : `${a.project}/${a.ticket}/${a.role}`; }
function renderPond(d){
  const list = $("#pondList"), empty = $("#pondEmpty"), note = d.notes.join(" ");
  if ($("#pondSay").textContent !== note) $("#pondSay").textContent = note;
  empty.hidden = !!d.agents.length; list.hidden = !d.agents.length;
  if (!d.agents.length && empty.dataset.shown !== d.empty){
    empty.dataset.shown = d.empty;
    fill(empty, koiFish("quiet"), el("p",{}, d.empty));
  }
  const several = new Set(d.agents.map(a=>a.project)).size > 1, keep = holdFocus(list);
  const keys = new Set(d.agents.map(pondKey));
  for (const [key, card] of pondCards) if (!keys.has(key)){ card.node.remove(); pondCards.delete(key); pondOpen.delete(key); }
  d.agents.forEach((a, i)=>{
    const key = pondKey(a), sig = JSON.stringify([a, several]);
    let card = pondCards.get(key);
    if (!card || card.sig !== sig){
      const node = pondCard(a, key, several);
      if (card) card.node.replaceWith(node);
      pondCards.set(key, card = {sig, node});
    }
    if (list.children[i] !== card.node) list.insertBefore(card.node, list.children[i] || null);
    const time = card.node.querySelector(".ptime");
    const took = pondTime(a);
    if (time.textContent !== took) time.textContent = took;
  });
  keep();
}
function pondTime(a){
  const from = parseTs(a.started_at), to = parseTs(a.ended_at);
  return (from && to ? forSecs((to - from)/1000) : forTime(a.started_at)) || "unknown";
}
function koiFish(extra){
  const s = el("span",{class:"pfish " + extra, "aria-hidden":"true"});
  s.innerHTML = FISH;  // a constant of this file, never data
  s.style.setProperty("--swim-at", `-${(Date.now()/1000) % 60}s`);  // a rebuilt fish goes on where the old one was
  return s;
}
function pondCard(a, key, several){
  const who = a.ticket ? `${a.role_name} on ${a.ticket}` : a.role_name, title = a.title || who;
  const open = a.run == null ? null : el("button",{type:"button",class:"ptitle","data-fk":"open "+key,"data-ticket":"pond:"+key,
    "aria-label":`${title}: watch the ${who}`,
    onclick:()=>openRun(a.project, {id:a.run, role:a.role_name, ticket:a.ticket || a.project, status:a.running ? "running" : "finished"})}, title);
  const fact = (name, value, cls)=>value === "" ? null : el("div",{}, el("dt",{}, name), el("dd",{class:cls}, value));
  const buttons = a.running && a.ticket ? runButtons(a.project, {id:a.run, role:a.role_name, ticket:a.ticket}) : [];
  buttons.forEach((b, i)=>{ b.dataset.fk = `run${i} ${key}`; });
  const why = a.warnings.length ? el("details",{class:"pwhy", open:pondOpen.has(key), ontoggle:e=>{ pondOpen[e.target.open ? "add" : "delete"](key); }},
    el("summary",{"data-fk":"why "+key}, "why"), el("ul",{}, ...a.warnings.map(w=>el("li",{}, w)))) : null;
  const work = [a.signals.turns, a.signals.files, a.signals.tests, a.load].filter(Boolean);
  return el("li",{class:`pcard ${POND_TINT[a.role] || ""}${a.warnings.length ? " warned" : ""}`},
    el("div",{class:"phead"}, koiFish(""),
      el("div",{class:"pwho"}, el("strong",{}, a.role_name), el("span",{class:"muted"}, [a.ticket, several ? a.project : null].filter(Boolean).join(" · "))),
      a.warning_word ? el("span",{class:"tag warn pbadge"}, "! " + a.warning_word) : null),
    el("h2",{}, open || title),
    a.phase ? el("p",{class:"pphase"}, a.phase) : null,
    el("dl",{class:"pfacts"}, fact("Time", "…", "ptime"), fact("Cost", a.cost), fact("Model", a.model)),
    work.length ? el("div",{class:"tags"}, ...work.map(x=>el("span",{class:"tag"}, x))) : null,
    why,
    buttons.length ? el("div",{class:"runctl"}, ...buttons) : null);
}
