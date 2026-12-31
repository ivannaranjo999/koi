// ---- The state sentence of the Pond: the one builder of its words. "needs you" is the only link.
const COUNT_WORDS = ["No","One","Two","Three","Four","Five","Six","Seven","Eight","Nine","Ten","Eleven","Twelve"];
const countWord = n => COUNT_WORDS[n] || String(n);
// s: {agents, needs (each null: not known yet), work (verbs of the work without AI, "running merge tests"), running,
// start, paused, offline}. Returns texts and {link} parts, in order.
function pondSentence(s){
  if (s.offline) return ["No connection to the dashboard. koi is trying again."];
  if (s.agents == null) return [];
  const n = s.agents, at = n === 1 ? "agent is" : "agents are";
  const work = pondWorkWords(s.work || []);
  const atWork = n && `${countWord(n)} ${at} ${s.paused ? "still " : ""}at work.`;
  const first = !s.running ? s.start
    : !work ? (n ? atWork + (s.paused ? " koi is paused." : "") : s.paused ? "koi is paused." : "The pond is quiet.")
    : n ? `${atWork} koi is ${s.paused ? "paused and " : ""}also ${work}.`
    : s.paused ? `koi is paused, but still ${work}.` : `koi is ${work}.`;
  if (!s.needs) return [first + (s.needs === 0 && s.running && !s.paused ? " Nothing needs you." : "")];
  const one = s.needs === 1;
  return [`${first} ${countWord(s.needs)} ${one ? "thing" : "things"} `, {link: one ? "needs you" : "need you"}, "."];
}
// Short also when much runs at once: two things are named, more are counted.
function pondWorkWords(verbs){
  const kinds = [...new Set(verbs)];
  return kinds.length > 2 ? `doing ${verbs.length} jobs without AI` : kinds.join(" and ");
}
// Redrawn only when the words change, so a refresh never takes the keyboard from the link.
function drawSentence(){
  const o = state.overview, box = $("#pondSentence");
  const needs = renderNeeds.error && !showNeedsCount.n ? null : showNeedsCount.n ?? null;
  const parts = pondSentence({agents: pondData && o ? pondData.agents.length : null, needs,  // no overview yet: koi may run, say nothing
    work: (pondData?.work || []).map(w=>w.verb),
    running: !!(o && o.supervisor && o.supervisor.running), start: o && o.start,
    paused: !!(o && o.speed && o.speed.paused), offline: pondOffline});
  const key = JSON.stringify(parts);
  if (box.dataset.shown === key) return;
  box.dataset.shown = key;
  const keep = holdFocus(box);
  fill(box, ...parts.map(p=>typeof p === "string" ? p
    : el("a",{href:"#/summary", "data-fk":"needs", onclick:e=>{ e.preventDefault(); goNeeds(); }}, p.link)));
  keep();
}
