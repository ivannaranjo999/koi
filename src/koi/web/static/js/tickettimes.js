// ---- Where a ticket's time went: one row per step of `times` (koi/ticket_times.py) with a plain bar, as long
// as its share of the longest step. The server words the label; times and durations are formatted here.
function timeStep(s, longest){
  const share = s.seconds ? Math.max(1, s.seconds/longest*100) : 0;
  const facts = [s.start ? whenEl(s.start) : s.end ? whenEl(s.end) : null, s.outcome && plainCode(s.outcome), s.cost===null ? null : money(s.cost)].filter(Boolean);
  return el("li",{class:`tstep ${s.kind}${s.running ? " now" : ""}`},
    el("span",{class:"tname"}, s.label),
    el("span",{class:"ttrack","aria-hidden":"true"}, el("i",{style:`width:${share.toFixed(1)}%`})),
    el("span",{class:"ttook"}, s.seconds===null ? "-" : forSecs(s.seconds)),
    el("span",{class:"tfacts muted small"}, ...facts.flatMap((f,i)=>i ? [" · ", f] : [f])));
}

function ticketTimes(times){
  if (!times || !times.steps.length) return null;
  const longest = Math.max(1, ...times.steps.map(s=>s.seconds||0));
  return el("div",{class:"ttimes"},
    el("p",{}, `Working ${times.working===null ? "-" : forSecs(times.working)}, waiting ${forSecs(times.waiting)}.`),
    el("ol",{}, ...times.steps.map(s=>timeStep(s, longest))));
}
