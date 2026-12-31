// ---- The Pond: the water with one fish per running agent of every project and a young one per work without AI (pondloop.js),
// under the state sentence (sentence.js). The same answer fills the agents of Now (summary.js).
// The words about a run come from the server (api_pond.py); only the running time is counted here.
let pondAsked = 0, pondData = null, pondOffline = false;

async function loadPond(){
  if (document.body.dataset.place === "board") return;
  const mine = ++pondAsked;
  try{
    const d = await api("/api/pond");
    if (mine === pondAsked){ pondData = d; pondOffline = false; renderPond(d); }
  }catch(e){ if (mine === pondAsked){ pondOffline = true; drawSentence(); } }
}
function pondKey(a){ return a.run != null ? `${a.project}/${a.run}` : `${a.project}/${a.ticket}/${a.role}`; }
function renderPond(d){
  pondShowAgents([...d.agents.map(pondRow), ...pondYoung(d).map(pondYoungRow)]);
  drawSentence();
  renderNow();
}
function pondTime(a){
  const from = parseTs(a.started_at), to = parseTs(a.ended_at);
  return (from && to ? forSecs((to - from)/1000) : forTime(a.started_at)) || "unknown";
}
// Without a ticket there is no ticket view: the run view opens.
function pondRun(a){
  openRun(a.project, {id:a.run, role:a.role_name, ticket:a.ticket || a.project, status:a.running ? "running" : "finished"});
}
// Who a row is, in words: the title of a run without one, on the water and in Now.
function pondWho(a){ return a.ticket ? `${a.role_name} on ${a.ticket}` : a.role_name; }
// A warning text with its mark, on the water and in Now; the space does not break, so the mark never stands alone.
function pondWarn(text){ return "!\u00a0" + text; }
// Work without AI (`work` of the answer): the pieces old enough for a fish, the name of each and its row.
function pondYoung(d){ return (d.work || []).filter(w=>w.fish); }
function pondWorkKey(w){ return `work:${w.project}/${w.key}`; }
function pondWorkTime(w){ return [w.label, forTime(w.since)].filter(Boolean).join(", "); }
// A ticket opens its ticket view; work without one is listed in Summary's Now.
function pondWorkOpen(w){ if (w.tickets.length) openTicket(w.project, w.tickets[0]); else location.hash = "#/summary"; }
function pondYoungRow(w){
  return {key:pondWorkKey(w), order:`work ${w.since || ""} ${pondWorkKey(w)}`, title:w.title, meta:pondWorkTime(w), brief:w.label,
    warned:false, young:true, open:()=>pondWorkOpen(w)};
}
// The label of one fish. brief is what stays when there is no room for the rest.
// Who works on what, in short: the one order for the fish label and Summary's Now.
function pondBrief(a, withProject){ return [a.ticket, a.role_name, withProject ? a.project : null].filter(Boolean).join(", "); }
function pondRow(a){
  const brief = pondBrief(a), warned = a.warnings.length > 0;
  const meta = [brief, pondTime(a), warned && a.warning_word ? pondWarn(a.warning_word) : null].filter(Boolean).join(", ");
  return {key:pondKey(a), order:`${a.started_at || ""} ${pondKey(a)}`, title:a.title || pondWho(a), meta, brief:warned ? pondWarn(brief) : brief, warned,
    open:()=>a.ticket ? openTicket(a.project, a.ticket) : a.run != null && pondRun(a)};
}
