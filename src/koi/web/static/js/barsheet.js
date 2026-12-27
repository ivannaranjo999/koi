// ---- The top bar on phones (T-295): one slim row. The rarely used controls move into the #barSheet dialog.
// The same buttons are moved, never copied, so ids, listeners and state stay one. Layout: css/phonebar.css.
const PHONE_BAR = matchMedia("(max-width:640px)");
const TUCKED = ["#projWrap","#meters","#pauseBtn","#stopall","#phoneBtn","#kaiBtn","#themeBtn"].map($);  // in page order
// Where each one sits on a wide screen: [node, parent, the node after it]. Last first, so that node is already back.
const BAR_PLACES = TUCKED.map(n=>[n, n.parentElement, n.nextElementSibling]).reverse();
function placeBar(){
  if (PHONE_BAR.matches){ $("#barSheetBody").append(...TUCKED); return; }
  for (const [n, parent, next] of BAR_PLACES) parent.insertBefore(n, next);
  if ($("#barSheet").open) $("#barSheet").close();
}
// Session and week of the pill on phones, null without a reading. The first window of a name is the all-models one.
function pillUsage(o){
  const all = o.usage && o.usage.windows || o.speed && o.speed.windows || [];
  const ws = ["session","week"].map(n=>all.find(w=>w.name===n && w.pct != null)).filter(Boolean);
  return ws.length ? el("span",{class:"pillusage"}, ...ws.flatMap(w=>[el("span",{}, " "+w.name+" "), el("b",{}, Math.round(w.pct)+"%")])) : null;
}
// Focus a bar control, or the button of the sheet that holds it.
function barFocus(sel){ const b = $(sel); (b.getClientRects().length ? b : $("#moreBtn")).focus(); }

$("#moreBtn").addEventListener("click", ()=>$("#barSheet").showModal());
$("#barSheetClose").addEventListener("click", ()=>$("#barSheet").close());
$("#barSheet").addEventListener("click", e=>{ if (e.target===$("#barSheet")) $("#barSheet").close(); });
// Closed before the button acts (capture): a toast or a second dialog must not sit behind the sheet. The theme shows at once.
$("#barSheetBody").addEventListener("click", e=>{ const b = e.target.closest("button, a"); if (b && b.id!=="themeBtn") $("#barSheet").close(); }, true);
$("#projWrap").addEventListener("change", ()=>{ if ($("#barSheet").open) $("#barSheet").close(); });
PHONE_BAR.addEventListener("change", placeBar);
placeBar();
