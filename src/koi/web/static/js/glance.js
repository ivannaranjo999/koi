// ---- Glance look (docs/glance.md): the usage bar, the wait word and the short agent line. Pure DOM and CSS.
// The words come from the server (`button`, `state`, `short`); this file holds no word list. An older
// snapshot without them falls back to the title. The symbols are decoration: a word or number is always beside them.
function mark(sym){ return el("span",{class:"gsym","aria-hidden":"true"}, sym); }
const clampPct = v => Math.max(0, Math.min(100, v));
// The one bar of a usage window: used, the even-pace line (`target`; none when unknown) and where koi stops.
function usageTrack(w, stop, attrs){
  return el("span", attrs, el("i",{style:`width:${clampPct(w.pct || 0)}%`}),
    w.target == null ? null : el("b",{class:"upassed",style:`left:${clampPct(Math.round(w.target))}%`,title:"Even pace: where usage should be now"}),
    stop == null ? null : el("b",{class:"ustop",style:`left:${clampPct(stop)}%`,title:"koi stops here (your reserve)"}));
}
// The words of one usage window: `pct`, `state`, `reset` and `label`, all of it as one text for screen readers.
function usageWords(w){
  const pct = w.pct == null ? "?" : Math.round(w.pct) + "%", state = w.state && w.state !== "?" ? w.state : "";
  const at = fmtShort(w.resets), reset = at ? "resets " + at : "reset ?";
  const label = [`${w.name} ${w.pct == null ? "usage unknown" : pct + " used"}`,
    w.target == null ? "even pace unknown" : `even pace ${Math.round(w.target)}%`, state, at ? reset : "reset time unknown"].filter(Boolean).join(", ");
  return {pct, state, reset, label};
}
// One usage window: name, bar (used, with a line at the even pace), number, pace, state word, reset.
function usageBar(w){
  const t = usageWords(w), pace = w.ahead == null ? "?" : (w.ahead > 0 ? "+" : "") + w.ahead;
  return el("span",{class:"ubar" + (t.state ? " " + t.state : "")},
    el("span",{class:"uname","aria-hidden":"true"}, w.name),
    usageTrack(w, stopAt(state.overview), {class:"utrack",role:"img","aria-label":t.label}),
    el("span",{class:"upct","aria-hidden":"true"}, t.pct),
    el("span",{class:"upace",title:"points used ahead (+) or behind (-) the even pace"}, pace),
    el("span",{class:"uword","aria-hidden":"true"}, t.state),
    el("span",{class:"ureset","aria-hidden":"true"}, t.reset));
}
// The short word of one wait reason (a queue reason, gate or group). `title` is the fallback; a raw code is made readable.
function waitWord(r, title){
  const code = String((r && r.code) || "");
  const you = code.startsWith("status:") || code === "approval" || code === "auto_merge_off";
  const plain = code.replace(/^status:/, "").replace(/_/g, " ");
  const word = (r && (r.short || r.word || r.title)) || (title !== code && title) || plain;
  return el("span",{class:"wword" + (you ? " you" : "")}, mark(you ? "! " : "· "), ...timeNodes(word));
}
// Work without AI (`label` and `since` from the server): `merge tests · no AI · 4 min`.
function workText(w, sep = " · "){ return [w.label, forTime(w.since)].filter(Boolean).join(sep); }
function workTag(w){ return el("span",{class:"tag work",title:"Runs now, without AI"}, workText(w)); }
// A page part that is redrawn every few seconds keeps the keyboard focus: call before the redraw, run the result after.
// Elements that can be focused again carry `data-fk`.
function holdFocus(box){
  const a = document.activeElement, key = a && box.contains(a) ? a.dataset.fk : null;
  return ()=>{ if (key) box.querySelector(`[data-fk="${CSS.escape(key)}"]`)?.focus({preventScroll:true}); };
}
