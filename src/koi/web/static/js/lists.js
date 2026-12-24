// ---- Shared list pieces of the Board, ticket view and the old pages.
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
